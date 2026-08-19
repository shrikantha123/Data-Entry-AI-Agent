"""
Dependency Injection — Application Assembly
===========================================

PURPOSE:
    This file assembles the `DataEntryOrchestrator` by pulling together the
    four individual services (Gmail, Vision, Gemini, Sheets).

WHY IT IS SO SHORT:
    Each service (e.g. `gmail_service.py`) now owns its own dependency factory
    function (e.g. `get_gmail_service()`).
    This means if you want to know how the Gmail client is built, you look in
    `gmail_service.py`.

    This file acts purely as the final "wiring board" for the FastAPI router.
    The router depends on `get_orchestrator`, which depends on the four
    services, which automatically initializes the whole system once.
"""

from fastapi import Depends

from src.service.gmail_service import GmailService, get_gmail_service
from src.service.vision_service import VisionOCRService, get_vision_service
from src.service.gemini_service import GeminiExtractionService, get_gemini_service
from src.service.sheets_service import SheetsService, get_sheets_service
from src.service.orchestrator import DataEntryOrchestrator


def get_orchestrator(
    gmail: GmailService = Depends(get_gmail_service),
    vision: VisionOCRService = Depends(get_vision_service),
    gemini: GeminiExtractionService = Depends(get_gemini_service),
    sheets: SheetsService = Depends(get_sheets_service),
) -> DataEntryOrchestrator:
    """
    Assemble and return the DataEntryOrchestrator with all four services injected.

    HOW FASTAPI CALLS THIS:
        When a route handler has `Depends(get_orchestrator)`, FastAPI calls this
        function. Before calling it, FastAPI resolves each parameter:
        - Depends(get_gmail_service)  → calls get_gmail_service() (cached)
        - Depends(get_vision_service) → calls get_vision_service() (cached)
        - Depends(get_gemini_service) → calls get_gemini_service() (cached)
        - Depends(get_sheets_service) → calls get_sheets_service() (cached)
        Then passes all four into get_orchestrator().

    The Orchestrator itself is cheap to create (no I/O) so we create a new one
    per request. The services inside it are expensive (API clients) but are
    cached — so they're built only once.
    """
    return DataEntryOrchestrator(
        gmail=gmail,
        vision=vision,
        gemini=gemini,
        sheets=sheets,
    )
