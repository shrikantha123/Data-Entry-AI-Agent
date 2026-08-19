"""
Vision OCR Service
==================

PURPOSE:
    Wraps the Google Cloud Vision API and extracts plain text from document
    images (PNG, JPG) and PDFs. The output is a raw text string that the
    Gemini service can then interpret.

WHY THIS EXISTS:
    Vision API is purely about converting pixels → text. Gemini is purely
    about converting text → structured data. Keeping these two concerns
    separate means you can swap either without touching the other.

WHO CREATES IT:
    core/dependencies.py — sets the credentials environment variable, builds
    the vision.ImageAnnotatorClient(), and passes it to VisionOCRService(client).

WHO CALLS IT:
    DataEntryOrchestrator (orchestrator.py), via extract_text().

WHAT ENTERS:
    extract_text(content_bytes, mime_type):
        content_bytes — raw bytes of the file
        mime_type     — e.g. "image/png", "application/pdf", "text/plain"

WHAT COMES OUT:
    A plain text string. Empty string if nothing was extracted.

ERRORS:
    VisionOCRError — raised if Vision API fails or PDF extraction fails.
    Note: We do NOT catch VisionOCRError inside this service. Only external
    (non-domain) exceptions are caught and converted.

SEPARATION BENEFIT:
    The Orchestrator no longer needs to know about mime types or PDF pages.
    It just calls extract_text(bytes, mime_type) and gets a string back.
"""

import io
import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from google.cloud import vision

from src.core.config import settings
from src.exception.custom_exceptions import VisionOCRError

logger = logging.getLogger(__name__)


class VisionOCRService:
    """
    Thin wrapper around Google Cloud Vision for document text extraction.

    The `client` parameter is a vision.ImageAnnotatorClient() instance
    built by dependencies.py. This service does not manage credentials.
    """

    def __init__(self, client: vision.ImageAnnotatorClient) -> None:
        self.client = client

    # ------------------------------------------------------------------
    # Public dispatcher — one entry point for the Orchestrator
    # ------------------------------------------------------------------

    def extract_text(self, content: bytes, mime_type: str) -> str:
        """
        Dispatch to the right extraction method based on file type.

        WHY THIS METHOD EXISTS:
            The Orchestrator should not need to know about mime types or file
            extension checks. It just hands over bytes and a mime type, and
            gets text back. All routing logic lives here.

        WHAT ENTERS:  file bytes + mime type string
        WHAT COMES OUT: extracted plain text (empty string if nothing found)
        ERRORS: Raises VisionOCRError if extraction fails
        """
        if _is_pdf(mime_type):
            return self._extract_from_pdf(content)

        if _is_image(mime_type):
            return self._extract_from_image(content)

        if _is_plain_text(mime_type):
            return _decode_text_bytes(content)

        logger.warning("Unsupported mime type for text extraction: '%s'. Skipping.", mime_type)
        return ""

    # ------------------------------------------------------------------
    # Private extraction methods
    # ------------------------------------------------------------------

    def _extract_from_image(self, image_bytes: bytes) -> str:
        """
        Send raw image bytes to Vision API and return the extracted text.

        ERRORS: Raises VisionOCRError if the API returns an error or fails.
        Note: We catch only non-VisionOCRError exceptions here.
        The `if response.error.message` check handles API-level errors
        (where the request succeeded but the API reported a problem).
        """
        try:
            image = vision.Image(content=image_bytes)
            response = self.client.document_text_detection(image=image)
        except Exception as exc:
            logger.error("Vision API request error: %s", exc)
            raise VisionOCRError(f"Vision API request failed during image OCR: {exc}") from exc

        if response.error.message:
            raise VisionOCRError(
                f"Vision API returned an error: {response.error.message}"
            )

        text = response.full_text_annotation.text if response.full_text_annotation else ""
        logger.info("Vision OCR extracted %d characters from image.", len(text))
        return text

    def _extract_from_pdf(self, pdf_bytes: bytes) -> str:
        """
        Extract text from a PDF by converting each page to an image,
        then running OCR on each page.

        Tries pdf2image first. If Poppler is missing/fails, falls back to
        pypdfium2 (pure Python/C rendered, no external Poppler required).
        If both image conversions fail, falls back to pdfplumber text layer extraction.
        """
        try:
            from pdf2image import convert_from_bytes
            return self._ocr_pdf_pages(pdf_bytes, convert_from_bytes)
        except VisionOCRError:
            raise
        except Exception as exc:
            logger.warning("pdf2image failed (%s). Trying pypdfium2.", exc)

        # Fallback 1: pypdfium2 (No Poppler required!)
        try:
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(pdf_bytes)
            page_texts = []
            for index, page in enumerate(pdf, start=1):
                image = page.render(scale=2).to_pil()
                image_bytes = _pil_image_to_bytes(image)
                page_text = self._extract_from_image(image_bytes)
                page_texts.append(f"--- Page {index} ---\n{page_text}")
            logger.info("Processed PDF with %d page(s) via pypdfium2 + Vision OCR.", len(pdf))
            return "\n\n".join(page_texts)
        except VisionOCRError:
            raise
        except Exception as exc:
            logger.warning("pypdfium2 failed (%s). Trying pdfplumber fallback.", exc)

        # Fallback 2: pdfplumber text layer
        text = self._extract_pdf_with_pdfplumber(pdf_bytes)
        if not text.strip():
            logger.warning("pdfplumber returned no text layer. PDF might be a scanned image.")
        return text

    def _ocr_pdf_pages(self, pdf_bytes: bytes, convert_from_bytes: Any) -> str:
        """
        Convert each PDF page to an image and OCR it.

        WHY SEPARATED:
            _extract_from_pdf handles the fallback logic. This method handles
            only the happy path of the pdf2image conversion. Separating them
            makes each function's job clear and keeps them small.
        """
        images = convert_from_bytes(pdf_bytes)
        page_texts = []

        for index, page_image in enumerate(images, start=1):
            image_bytes = _pil_image_to_bytes(page_image)
            # Note: _extract_from_image can raise VisionOCRError.
            # We let it propagate — _extract_from_pdf handles it.
            page_text = self._extract_from_image(image_bytes)
            page_texts.append(f"--- Page {index} ---\n{page_text}")

        logger.info("Processed PDF with %d page(s) via Vision OCR.", len(images))
        return "\n\n".join(page_texts)

    def _extract_pdf_with_pdfplumber(self, pdf_bytes: bytes) -> str:
        """
        Fallback: extract text directly from a PDF's text layer using pdfplumber.

        This works for digitally-created PDFs (not scanned images).
        If pdfplumber also fails, we raise VisionOCRError.
        """
        try:
            import pdfplumber
            with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
                pages = [page.extract_text() or "" for page in pdf.pages]
                text = "\n\n".join(pages)
                logger.info("pdfplumber extracted %d characters from PDF.", len(text))
                return text
        except Exception as exc:
            raise VisionOCRError(
                "All PDF text extraction methods failed (pdf2image and pdfplumber)."
            ) from exc


# ------------------------------------------------------------------
# Pure module-level helpers (no class state needed)
# ------------------------------------------------------------------

def _is_pdf(mime_type: str) -> bool:
    """True if mime_type indicates a PDF file."""
    return "pdf" in mime_type.lower()


def _is_image(mime_type: str) -> bool:
    """True if mime_type indicates an image file."""
    return any(t in mime_type.lower() for t in ("image", "png", "jpeg", "jpg", "tiff"))


def _is_plain_text(mime_type: str) -> bool:
    """True if mime_type indicates a plain text or CSV file."""
    return any(t in mime_type.lower() for t in ("text", "csv"))


def _decode_text_bytes(content: bytes) -> str:
    """Decode raw text file bytes to a UTF-8 string."""
    return content.decode("utf-8", errors="ignore")


def _pil_image_to_bytes(pil_image: Any) -> bytes:
    """Convert a PIL Image object to JPEG bytes for Vision API."""
    buffer = io.BytesIO()
    pil_image.save(buffer, format="JPEG")
    return buffer.getvalue()


# ==============================================================================
# DEPENDENCY INJECTION (FACTORY)
# ==============================================================================

@lru_cache(maxsize=1)
def get_vision_service() -> VisionOCRService:
    """
    Build a VisionOCRService backed by a Cloud Vision ImageAnnotatorClient.

    Sets GOOGLE_APPLICATION_CREDENTIALS environment variable if the credentials
    file exists, then initializes the Vision client.

    ERRORS: Raises VisionOCRError if the client cannot be initialized.
    """
    logger.info("Building Vision OCR service client (runs once).")
    _configure_vision_credentials()
    client = _build_vision_client()
    return VisionOCRService(client)


def _configure_vision_credentials() -> None:
    """
    Set the GOOGLE_APPLICATION_CREDENTIALS env var for the Vision client.

    The Vision SDK reads this variable automatically when creating the client.
    We only set it if the file exists — if it doesn't, the SDK will use
    Application Default Credentials (ADC) or fail with a clear error.
    """
    cred_path = Path(settings.google_application_credentials)
    if cred_path.exists():
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = str(cred_path)
        logger.info("Vision credentials set from '%s'.", cred_path)
    else:
        logger.warning(
            "Vision credentials file not found at '%s'. "
            "Vision OCR will use Application Default Credentials or fail.",
            cred_path,
        )


def _build_vision_client() -> vision.ImageAnnotatorClient:
    """
    Create the Cloud Vision ImageAnnotatorClient.

    ERRORS: Raises VisionOCRError if initialization fails.
    """
    try:
        return vision.ImageAnnotatorClient()
    except Exception as exc:
        raise VisionOCRError("Failed to initialize Cloud Vision client.") from exc
