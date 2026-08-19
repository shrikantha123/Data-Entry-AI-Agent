"""
Data Entry Orchestrator
=======================

PURPOSE:
    Coordinates the four services (Gmail, Vision, Gemini, Sheets) in the
    correct order to process a full inbox scan. This is the pipeline controller.

WHY THIS EXISTS:
    Without an orchestrator, the router would need to call each service
    directly and know the correct order, error handling strategy, and data
    flow between them. That couples the HTTP layer to business logic.

    The Orchestrator owns the workflow. The Router owns HTTP concerns.

WHAT THE ORCHESTRATOR DOES NOT DO:
    - It does NOT implement Gmail API calls (that's GmailService's job)
    - It does NOT implement OCR (that's VisionOCRService's job)
    - It does NOT implement AI extraction (that's GeminiExtractionService's job)
    - It does NOT implement Sheets writing (that's SheetsService's job)
    - It does NOT build or authenticate any clients

WHO CREATES IT:
    core/dependencies.py — assembles the four services and passes them
    to DataEntryOrchestrator(gmail, vision, gemini, sheets).

WHO CALLS IT:
    router/agent_router.py — the /trigger endpoint calls process_inbox().

WHAT ENTERS:
    process_inbox() — no arguments (configuration is in the injected services)

WHAT COMES OUT:
    PipelineResult — a Pydantic model describing the full run result.

ERROR STRATEGY (PER EMAIL):
    We catch DataEntryAgentException per email, record the failure, and
    continue with the next email. This means one bad email doesn't stop
    the entire pipeline run.

    We do NOT catch bare Exception. If an unexpected programming error
    occurs (e.g., a bug in our code), it should bubble up and surface
    clearly — not be silently swallowed.

    If Gmail itself fails (can't fetch the inbox at all), we raise
    OrchestratorError immediately — there's nothing to process.
"""

import base64
import io
import logging
from typing import List, Optional

from src.service.gmail_service import GmailService
from src.service.vision_service import VisionOCRService
from src.service.gemini_service import GeminiExtractionService
from src.service.sheets_service import SheetsService
from src.schema.pipeline import PipelineResult, ProcessedEmailResult, AttachmentSummary
from src.exception.custom_exceptions import DataEntryAgentException
from src.core.config import settings

logger = logging.getLogger(__name__)


class DataEntryOrchestrator:
    """
    Coordinates the full Gmail → Vision → Gemini → Sheets pipeline.

    Receives all four services via constructor injection. It never builds
    clients, authenticates, or manages credentials — it only calls service
    methods in the right order.
    """

    def __init__(
        self,
        gmail: GmailService,
        vision: VisionOCRService,
        gemini: GeminiExtractionService,
        sheets: SheetsService,
    ) -> None:
        self.gmail = gmail
        self.vision = vision
        self.gemini = gemini
        self.sheets = sheets

    def process_inbox(self) -> PipelineResult:
        """
        Run the full pipeline: fetch emails, process attachments, write to Sheets.

        STEP 1: Fetch unread message IDs from Gmail.
        STEP 2: For each message, get details and attachments.
        STEP 3: For each attachment, extract text via Vision OCR.
        STEP 4: Extract structured invoice data via Gemini.
        STEP 5: Write the invoice to Google Sheets.
        STEP 6: Mark the email as read.

        WHAT ENTERS:  Nothing (services carry their own configuration)
        WHAT COMES OUT: PipelineResult with per-email results
        ERRORS:
            - If Gmail fetch fails → GmailServiceError bubbles up immediately
            - If processing one email fails → recorded as FAILED, pipeline continues
        """
        logger.info("Pipeline started: scanning Gmail inbox.")
        message_stubs = self.gmail.fetch_unread_messages(settings.gmail_search_query)
        logger.info("Found %d message(s) to process.", len(message_stubs))

        results: List[ProcessedEmailResult] = []

        for stub in message_stubs:
            message_id = stub.get("id")
            if not message_id:
                continue
            result = self._process_one_email(message_id)
            results.append(result)

        return _build_pipeline_result(message_stubs, results)

    def _process_one_email(self, message_id: str) -> ProcessedEmailResult:
        """
        Process a single email through the full pipeline.

        WHY SEPARATED:
            Isolates per-email logic and its error handling. process_inbox()
            stays clean — it just iterates and collects results.

        ERRORS:
            DataEntryAgentException is caught here so we can record the failure
            and continue with other emails.
            Unexpected exceptions (bugs) are NOT caught — they propagate up.
        """
        try:
            details = self.gmail.get_message_details(message_id)
            attachments_raw = self.gmail.extract_attachments(message_id, details["payload"])

            attachment_summaries, extracted_records = self._process_attachments(
                attachments_raw, message_id
            )

            if attachment_summaries:
                self.gmail.mark_as_read(message_id)

            return ProcessedEmailResult(
                message_id=message_id,
                subject=details.get("subject", ""),
                sender=details.get("sender", ""),
                date=details.get("date", ""),
                attachments=attachment_summaries,
                extracted_records=extracted_records,
                status="SUCCESS",
            )

        except DataEntryAgentException as exc:
            logger.error(
                "Pipeline error for message '%s': [%s] %s",
                message_id, exc.error_code, exc.message,
            )
            return ProcessedEmailResult(
                message_id=message_id,
                subject="",
                sender="",
                date="",
                attachments=[],
                extracted_records=[],
                status="FAILED",
                error=exc.message,
            )

    def _process_attachments(
        self,
        attachments_raw: list,
        message_id: str,
    ) -> tuple[list, list]:
        """
        Process each attachment: OCR → Gemini extraction → Sheets write.

        Returns a tuple of:
            (attachment_summaries, extracted_records)

        Processes all attachments even if one fails. A failed attachment
        is logged but does not stop others from being processed.

        WHY TWO RETURN VALUES AS A TUPLE:
            Both lists are always created together. Returning them as a tuple
            keeps the method signature simple without creating a throwaway schema.
        """
        attachment_summaries: List[AttachmentSummary] = []
        extracted_records: List[dict] = []

        for attachment in attachments_raw:
            thumbnail = _generate_thumbnail(
                attachment["content"], attachment["mime_type"]
            )
            summary = AttachmentSummary(
                filename=attachment["filename"],
                mime_type=attachment["mime_type"],
                size_bytes=attachment["size_bytes"],
                thumbnail_b64=thumbnail,
            )
            attachment_summaries.append(summary)

            try:
                self._process_one_attachment(attachment, extracted_records)
            except DataEntryAgentException as exc:
                logger.warning(
                    "Skipping attachment '%s' in message '%s': [%s] %s",
                    attachment["filename"], message_id, exc.error_code, exc.message,
                )

        return attachment_summaries, extracted_records

    def _process_one_attachment(
        self,
        attachment: dict,
        extracted_records: list,
    ) -> None:
        """
        Run OCR, Gemini extraction, and Sheets write for one attachment.

        Mutates `extracted_records` by appending the invoice dict if successful.

        WHY MUTATE THE LIST:
            The parent method (_process_attachments) owns the list. Passing it
            in and appending here avoids returning values from a method that is
            already inside a loop, keeping the code flow simple.
        """
        filename = attachment["filename"]
        mime_type = attachment["mime_type"]
        content = attachment["content"]

        text = self.vision.extract_text(content, mime_type)

        if not text.strip():
            logger.info("No text extracted from '%s'. Skipping Gemini.", filename)
            return

        invoice = self.gemini.extract_invoice(text, filename=filename)
        self.sheets.append_invoice(invoice)
        extracted_records.append(invoice.model_dump())


# ------------------------------------------------------------------
# Pure module-level helpers
# ------------------------------------------------------------------

def _generate_thumbnail(content: bytes, mime_type: str) -> Optional[str]:
    """
    Render a compact JPEG thumbnail from the attachment bytes.

    For PDFs   — renders page 1 via pypdfium2 at 80 % scale.
    For images — resizes to fit within 800×1200 px and converts to JPEG.

    Returns a base64-encoded JPEG string, or None if generation fails.
    Failures are non-fatal: the pipeline continues without a thumbnail.
    """
    try:
        if "pdf" in mime_type.lower():
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(content)
            page = pdf[0]
            pil_img = page.render(scale=0.8).to_pil()
        elif any(t in mime_type.lower() for t in ("image", "png", "jpeg", "jpg")):
            from PIL import Image
            pil_img = Image.open(io.BytesIO(content))
            pil_img.thumbnail((800, 1200))
            pil_img = pil_img.convert("RGB")
        else:
            return None

        buf = io.BytesIO()
        pil_img.convert("RGB").save(buf, format="JPEG", quality=72)
        return base64.b64encode(buf.getvalue()).decode()
    except Exception as exc:
        logger.debug("Thumbnail generation skipped: %s", exc)
        return None


def _build_pipeline_result(
    message_stubs: list,
    results: List[ProcessedEmailResult],
) -> PipelineResult:
    """
    Assemble the final PipelineResult from the raw stubs and per-email results.

    WHY A SEPARATE FUNCTION:
        Keeps process_inbox() focused on the workflow loop. The counting and
        wrapping logic lives here, out of the way.
    """
    total_processed = sum(1 for r in results if r.status == "SUCCESS")
    return PipelineResult(
        status="completed",
        total_messages_found=len(message_stubs),
        total_messages_processed=total_processed,
        results=results,
    )
