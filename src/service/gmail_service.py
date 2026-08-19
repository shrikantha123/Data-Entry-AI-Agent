"""
Gmail API Service
=================

PURPOSE:
    Wraps the Google Gmail API client and provides clean, purpose-named
    methods for every Gmail operation the application needs.

WHY THIS EXISTS:
    The raw Gmail API returns deeply nested dictionaries with cryptic keys.
    This service translates those into clean Python data structures that the
    rest of the application can use without knowing anything about the Gmail API.

WHO CREATES IT:
    core/dependencies.py — the build_gmail_service() function authenticates
    with OAuth, builds the underlying googleapiclient resource, and passes
    it to GmailService(client). The Orchestrator receives an already-ready
    GmailService — it never touches OAuth.

WHO CALLS IT:
    DataEntryOrchestrator (orchestrator.py)

WHAT ENTERS (per method):
    - fetch_unread_messages(): the Gmail search query string
    - get_message_details(): a message ID string
    - extract_attachments(): a message ID and the payload dict from Gmail
    - mark_as_read(): a message ID

WHAT COMES OUT:
    - fetch_unread_messages() → List[{"id": str, "threadId": str}]
    - get_message_details()   → {"id", "subject", "sender", "date", "payload"}
    - extract_attachments()   → List[{"filename", "mime_type", "size_bytes", "content": bytes}]
    - mark_as_read()          → None (side-effect only)

ERRORS:
    All Gmail API errors are caught here and re-raised as GmailServiceError.
    The caller (Orchestrator) does not need to know anything about the Gmail API.
"""

import base64
import logging
from functools import lru_cache
from pathlib import Path
from typing import List, Dict, Any, Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from src.core.config import settings
from src.exception.custom_exceptions import GmailServiceError

logger = logging.getLogger(__name__)


class GmailService:
    """
    Thin, focused wrapper around the Gmail API client.

    The `client` parameter is the resource object returned by
    googleapiclient.discovery.build('gmail', 'v1', credentials=...).
    This object is created in dependencies.py, not here.
    """

    def __init__(self, client: Any) -> None:
        # We accept Any because googleapiclient's Resource type is generated
        # dynamically and has no importable type annotation.
        self.client = client

    # ------------------------------------------------------------------
    # Public methods — one clear job each
    # ------------------------------------------------------------------

    def fetch_unread_messages(self, query: str) -> List[Dict[str, Any]]:
        """
        Fetch the list of unread message stubs from the Gmail inbox.

        Returns a list of {"id": ..., "threadId": ...} dicts.
        These are *stubs* — they only contain IDs. To get the actual
        content, call get_message_details() with each ID.

        ERRORS: Raises GmailServiceError if the API call fails.
        """
        try:
            response = (
                self.client.users()
                .messages()
                .list(userId="me", q=query)
                .execute()
            )
            messages = response.get("messages", [])
            logger.info("Found %d unread messages matching query '%s'.", len(messages), query)
            return messages
        except Exception as exc:
            raise GmailServiceError(
                f"Failed to fetch messages from Gmail with query '{query}'."
            ) from exc

    def get_message_details(self, message_id: str) -> Dict[str, Any]:
        """
        Retrieve the full payload and key headers for one email message.

        Returns a clean dict with: id, subject, sender, date, payload.
        The 'payload' key contains the raw Gmail payload needed by
        extract_attachments().

        ERRORS: Raises GmailServiceError if the API call fails.
        """
        try:
            raw = (
                self.client.users()
                .messages()
                .get(userId="me", id=message_id, format="full")
                .execute()
            )
        except Exception as exc:
            raise GmailServiceError(
                f"Failed to retrieve message details for ID '{message_id}'."
            ) from exc

        headers = _parse_headers(raw.get("payload", {}).get("headers", []))
        return {
            "id": message_id,
            "thread_id": raw.get("threadId"),
            "subject": headers.get("subject", "(No Subject)"),
            "sender": headers.get("from", "Unknown"),
            "date": headers.get("date", ""),
            "payload": raw.get("payload", {}),
        }

    def extract_attachments(
        self, message_id: str, payload: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        """
        Walk the email payload tree and download all attachment files.

        Gmail emails are structured as trees of "parts". Each part can be
        text, HTML, or an attachment. Attachments have an 'attachmentId'
        that we use to fetch the binary content.

        Returns a list of:
            {
                "filename": str,
                "mime_type": str,
                "size_bytes": int,
                "content": bytes,   ← the actual file content
            }

        ERRORS:
            Raises GmailServiceError if an individual attachment download fails.
            We raise (not just log) because a failed download means we cannot
            process that attachment — the caller (Orchestrator) decides whether
            to skip or fail the whole email.
        """
        attachments: List[Dict[str, Any]] = []
        self._collect_attachments(message_id, payload.get("parts", []), attachments)
        return attachments

    def mark_as_read(self, message_id: str) -> None:
        """
        Remove the UNREAD label from a processed email.

        This is a best-effort operation. If it fails, we log a warning but
        do NOT raise — the pipeline result has already been recorded and
        raising here would be misleading.
        """
        try:
            self.client.users().messages().modify(
                userId="me",
                id=message_id,
                body={"removeLabelIds": ["UNREAD"]},
            ).execute()
            logger.info("Marked message '%s' as READ.", message_id)
        except Exception as exc:
            # We intentionally do not raise here. Failing to mark a message
            # as read is a minor, recoverable issue. The next pipeline run
            # will simply find the same message and re-process it.
            logger.warning(
                "Could not mark message '%s' as read: %s", message_id, exc
            )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _collect_attachments(
        self,
        message_id: str,
        parts: List[Dict[str, Any]],
        result: List[Dict[str, Any]],
    ) -> None:
        """
        Recursively traverse email parts and download attachments into `result`.

        WHY RECURSIVE:
            Gmail emails can be "multipart/mixed" (a file attached to a multipart
            message). Each multipart part can itself contain more parts. We walk
            the full tree to find every attachment regardless of nesting depth.
        """
        for part in parts:
            attachment_id = part.get("body", {}).get("attachmentId")
            filename = part.get("filename")

            if filename and attachment_id:
                file_bytes = self._download_attachment(message_id, attachment_id, filename)
                result.append({
                    "filename": filename,
                    "mime_type": part.get("mimeType", "application/octet-stream"),
                    "size_bytes": len(file_bytes),
                    "content": file_bytes,
                })

            # Recurse into nested parts (e.g. multipart/mixed)
            nested_parts = part.get("parts", [])
            if nested_parts:
                self._collect_attachments(message_id, nested_parts, result)

    def _download_attachment(
        self, message_id: str, attachment_id: str, filename: str
    ) -> bytes:
        """
        Fetch one attachment from the Gmail API and decode its Base64 content.

        Gmail stores attachments as URL-safe Base64 strings. We decode them
        back to raw bytes so the rest of the pipeline can process the file.

        ERRORS: Raises GmailServiceError if the download fails.
        """
        try:
            response = (
                self.client.users()
                .messages()
                .attachments()
                .get(userId="me", messageId=message_id, id=attachment_id)
                .execute()
            )
            raw_data = response.get("data","")
            file_bytes = base64.urlsafe_b64decode(raw_data.encode("UTF-8"))
            logger.info(
                "Downloaded attachment '%s' (%d bytes).", filename, len(file_bytes)
            )
            return file_bytes
        except Exception as exc:
            raise GmailServiceError(
                f"Failed to download attachment '{filename}' from message '{message_id}'."
            ) from exc


# ------------------------------------------------------------------
# Module-level helper (not a method — no need for self)
# ------------------------------------------------------------------

def _parse_headers(headers: List[Dict[str, str]]) -> Dict[str, str]:
    """
    Convert the Gmail header list into a simple lowercase-key dict.

    Gmail returns headers as: [{"name": "Subject", "value": "Hello"}, ...]
    We convert that to: {"subject": "Hello", ...}

    This is a pure function with no side effects. It lives at module level
    because it doesn't need any instance state — it's just a data transformation.
    """
    return {h["name"].lower(): h["value"] for h in headers}


# ==============================================================================
# DEPENDENCY INJECTION (FACTORY)
# ==============================================================================

@lru_cache(maxsize=1)
def get_gmail_service() -> GmailService:
    """
    Build a GmailService backed by an authenticated Gmail API client.

    STEP 1: Load or refresh OAuth credentials from token.json.
    STEP 2: If no valid credentials, run the local OAuth flow to get new ones.
    STEP 3: Save the (possibly refreshed) token back to disk.
    STEP 4: Build the googleapiclient resource.
    STEP 5: Wrap it in GmailService and return.

    The @lru_cache means all of this happens ONCE per application lifetime.

    ERRORS: Raises GmailServiceError if credentials are missing or OAuth fails.
    """
    logger.info("Building Gmail service client (runs once).")
    creds = _load_gmail_credentials()
    creds = _ensure_valid_gmail_credentials(creds)
    _save_gmail_credentials(creds)
    gmail_api_client = _build_gmail_api_client(creds)
    return GmailService(gmail_api_client)
  


def _load_gmail_credentials() -> Optional[Credentials]:
    """
    Load saved OAuth credentials from token.json, if the file exists.

    Returns None if the file doesn't exist or cannot be read.
    A None return causes the caller to start a fresh OAuth flow.
    """
    token_path = Path(settings.gmail_token_file)
    if not token_path.exists():
        return None
    try:
        return Credentials.from_authorized_user_file(
            str(token_path), settings.gmail_scopes
        )
    except Exception as exc:
        logger.warning("Could not load Gmail token file: %s", exc)
        return None


def _ensure_valid_gmail_credentials(creds: Optional[Credentials]) -> Credentials:
    """
    Return valid credentials — refreshing if expired, or running OAuth if needed.

    ERRORS: Raises GmailServiceError if client_secret.json is missing or OAuth fails.
    """
    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            logger.info("Gmail OAuth token refreshed.")
            return creds
        except Exception as exc:
            logger.warning("Failed to refresh Gmail token: %s. Starting new OAuth flow.", exc)

    return _run_gmail_oauth_flow()


def _run_gmail_oauth_flow() -> Credentials:
    """
    Run the local OAuth consent screen to obtain new Gmail credentials.

    Opens a browser at Google's OAuth URL. After the user consents,
    Google redirects to localhost:gmail_oauth_port with the auth code.

    NOTE: gmail_oauth_port in .env must match the redirect URI registered
    in your Google Cloud Console OAuth client settings.

    ERRORS: Raises GmailServiceError if client_secret.json is missing or flow fails.
    """
    secret_path = Path(settings.gmail_client_secret_file)
    if not secret_path.exists():
        raise GmailServiceError(
            f"Gmail client_secret.json not found at '{secret_path}'. "
            "Download it from Google Cloud Console → APIs & Services → Credentials."
        )
    try:
        flow = InstalledAppFlow.from_client_secrets_file(
            str(secret_path), settings.gmail_scopes
        )
        creds = flow.run_local_server(port=settings.gmail_oauth_port)
        logger.info("Gmail OAuth flow completed successfully.")
        return creds
    except Exception as exc:
        raise GmailServiceError("Gmail OAuth authorization flow failed.") from exc


def _save_gmail_credentials(creds: Credentials) -> None:
    """
    Persist credentials to token.json so the next startup skips OAuth.

    Failure here is non-fatal — we log a warning and continue.
    The application will just need to re-run OAuth next startup.
    """
    token_path = Path(settings.gmail_token_file)
    try:
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(creds.to_json(), encoding="utf-8")
    except Exception as exc:
        logger.warning("Could not save Gmail token to disk: %s", exc)


def _build_gmail_api_client(creds: Credentials):
    """
    Build the googleapiclient Gmail API resource object.

    ERRORS: Raises GmailServiceError if the client cannot be built.
    """
    try:
        return build("gmail", "v1", credentials=creds)
    except Exception as exc:
        raise GmailServiceError("Failed to build Gmail API client.") from exc


