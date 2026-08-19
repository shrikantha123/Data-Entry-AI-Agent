"""
Gemini Extraction Service
=========================

PURPOSE:
    Sends document text to the Google Gemini AI model and receives back
    a validated, structured InvoiceData object.

WHY THIS EXISTS:
    Gemini's job is to "understand" unstructured text and convert it into
    a structured format we can store. This service owns that entire conversation:
    building the prompt, calling the API, and validating the response with Pydantic.

WHO CREATES IT:
    core/dependencies.py — creates genai.Client(api_key=...) and passes it to
    GeminiExtractionService(client). This service does not touch API keys.

WHO CALLS IT:
    DataEntryOrchestrator (orchestrator.py)

WHAT ENTERS:
    extract_invoice(text, filename):
        text     — the raw OCR text from a document
        filename — used only for logging and prompting context

WHAT COMES OUT:
    InvoiceData — a validated Pydantic model with structured invoice fields.

ERRORS:
    GeminiExtractionError — raised for:
        - empty input text
        - Gemini API returning empty response
        - Gemini API call failing (network, auth, quota)
        - Pydantic validation failing on Gemini's JSON response

THE BUG THIS FILE FIXES:
    The original code had:

        try:
            ...
            invoice_data = InvoiceData.model_validate_json(response.text)
            return invoice_data
        except Exception as e:
            raise GeminiExtractionError(f"Failed: {e}")  ← BUG

    The problem: 'except Exception' catches GeminiExtractionError too
    (because GeminiExtractionError IS an Exception). So if we raise a
    GeminiExtractionError for an empty response, the outer except catches it
    immediately and wraps it in a NEW GeminiExtractionError — losing the
    original message.

    The fix: catch only the specific external exceptions, never your own.
"""

import logging
import random
import time
from functools import lru_cache

from google import genai
from google.genai import types

from src.core.config import settings
from src.schema.invoice import InvoiceData
from src.exception.custom_exceptions import GeminiExtractionError

logger = logging.getLogger(__name__)

# The prompt template for Gemini. Defined at module level because it is
# a constant — it never changes at runtime. Keeping it here (not inside the
# method) makes it easy to read and modify without digging into function bodies.
_EXTRACTION_PROMPT = """
You are an expert financial data entry assistant.
Analyze the following text extracted from document '{filename}' and extract
all invoice details according to the requested JSON schema.

DOCUMENT TEXT:
\"\"\"
{text}
\"\"\"
"""


class GeminiExtractionService:
    """
    Thin wrapper around the Gemini AI client for structured data extraction.

    The `client` parameter is a genai.Client instance built by dependencies.py.
    This service does not manage API keys or client initialization.
    """

    def __init__(self, client: genai.Client) -> None:
        self.client = client

    def extract_invoice(self, text: str, filename: str = "") -> InvoiceData:
        """
        Extract structured invoice data from raw document text.

        PURPOSE:
            Build a prompt, call Gemini with a structured output config
            (asking for JSON matching InvoiceData schema), parse the response.

        WHAT ENTERS:
            text     — plain text extracted from a document by Vision OCR
            filename — original filename, included in prompt for context

        WHAT COMES OUT:
            InvoiceData — a Pydantic model with validated invoice fields

        ERRORS:
            GeminiExtractionError if:
            - text is empty
            - Gemini returns empty response
            - Gemini API call fails (we catch googleapi / network errors here)
            - Pydantic validation fails on the response JSON
        """
        _require_non_empty_text(text, filename)

        prompt = _EXTRACTION_PROMPT.format(filename=filename, text=text)
        raw_response = self._call_gemini(prompt, filename)
        invoice = _parse_invoice_response(raw_response, filename)

        logger.info(
            "Gemini extracted invoice #%s from '%s'.",
            invoice.invoice_number, filename,
        )
        return invoice

    def _call_gemini(self, prompt: str, filename: str) -> str:
        """
        Send the prompt to Gemini and return the raw text response.

        WHY SEPARATED:
            Isolates the API call. If you want to test the prompt building or
            the response parsing without a real Gemini API call, you can mock
            just this method.

        RETRY LOGIC:
            Gemini returns HTTP 429 (Too Many Requests / RESOURCE_EXHAUSTED)
            when the free-tier quota is hit. Instead of failing immediately, we
            retry up to `settings.gemini_max_retries` times with exponential
            backoff + ±25 % random jitter to avoid thundering-herd collisions.

            Attempt delays (default: initial=2 s, doubles each round):
              Attempt 1 → wait ~2 s
              Attempt 2 → wait ~4 s
              Attempt 3 → wait ~8 s
              Attempt 4 → wait ~16 s
              Attempt 5 → wait ~32 s
            After all retries are exhausted, GeminiExtractionError is raised.

        ERRORS:
            Raises GeminiExtractionError for API failures after all retries.
            We catch only non-domain exceptions (google API errors, network errors).
            We do NOT catch GeminiExtractionError here.
        """
        max_retries = settings.gemini_max_retries
        delay = settings.gemini_retry_initial_delay
        last_exc: Exception | None = None

        for attempt in range(1, max_retries + 2):  # +2 → first is attempt 1, last is attempt (max_retries+1)
            try:
                response = self.client.models.generate_content(
                    model=settings.gemini_model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=InvoiceData,
                        temperature=0.1,
                    ),
                )
                # Success — break out of the retry loop.
                break

            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                exc_str = str(exc).lower()
                is_rate_limit = any(
                    token in exc_str
                    for token in ("429", "resource_exhausted", "too many requests", "quota")
                )

                if is_rate_limit and attempt <= max_retries:
                    # Add ±25 % jitter so parallel workers don't all retry in sync.
                    jitter = delay * 0.25 * (2 * random.random() - 1)
                    wait = delay + jitter
                    logger.warning(
                        "Gemini rate-limited (429) for '%s' — attempt %d/%d. "
                        "Retrying in %.1f s.",
                        filename, attempt, max_retries, wait,
                    )
                    time.sleep(wait)
                    delay *= 2  # Exponential backoff
                else:
                    # Non-retryable error, or retries exhausted on rate-limit.
                    raise GeminiExtractionError(
                        f"Gemini API call failed for file '{filename}'."
                    ) from exc
        else:
            # The for-loop completed without a successful break — all retries exhausted.
            raise GeminiExtractionError(
                f"Gemini API call failed for file '{filename}' after {max_retries} retries "
                f"(rate limit not resolved)."
            ) from last_exc

        if not response.text:
            raise GeminiExtractionError(
                f"Gemini returned an empty response for file '{filename}'."
            )

        return response.text


# ------------------------------------------------------------------
# Pure module-level helpers
# ------------------------------------------------------------------

def _require_non_empty_text(text: str, filename: str) -> None:
    """
    Validate that we have actual text to send to Gemini.

    WHY A SEPARATE FUNCTION:
        A single-purpose validation function is easier to read and test
        than burying an if-check inside extract_invoice().
    """
    if not text.strip():
        raise GeminiExtractionError(
            f"Cannot extract invoice: empty text provided for file '{filename}'."
        )


def _parse_invoice_response(raw_json: str, filename: str) -> InvoiceData:
    """
    Parse and validate the Gemini JSON response into an InvoiceData model.

    WHY A SEPARATE FUNCTION:
        Isolates Pydantic validation from the API call. If Gemini returns
        valid JSON but it doesn't match InvoiceData's schema, this function
        raises GeminiExtractionError with a clear message.

    ERRORS:
        Raises GeminiExtractionError if Pydantic validation fails.
        We catch only pydantic.ValidationError here — not all exceptions.
    """
    from pydantic import ValidationError
    try:
        return InvoiceData.model_validate_json(raw_json)
    except ValidationError as exc:
        raise GeminiExtractionError(
            f"Gemini response for '{filename}' did not match the expected invoice schema."
        ) from exc


# ==============================================================================
# DEPENDENCY INJECTION (FACTORY)
# ==============================================================================

@lru_cache(maxsize=1)
def get_gemini_service() -> GeminiExtractionService:
    """
    Build a GeminiExtractionService backed by a genai.Client.

    ERRORS: Raises GeminiExtractionError if the API key is missing or the
            client cannot be initialized.
    """
    logger.info("Building Gemini extraction service client (runs once).")
    if not settings.gemini_api_key:
        raise GeminiExtractionError(
            "GEMINI_API_KEY is not set. Add it to your .env file."
        )
    try:
        client = genai.Client(api_key=settings.gemini_api_key)
        return GeminiExtractionService(client)
    except Exception as exc:
        raise GeminiExtractionError("Failed to initialize Gemini client.") from exc
