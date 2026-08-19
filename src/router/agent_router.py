"""
FastAPI Agent Router
====================

PURPOSE:
    Defines the HTTP endpoints for the Data Entry Agent API.
    Translates HTTP requests into orchestrator calls, and orchestrator
    results into HTTP responses.

WHY THIS EXISTS:
    Separating HTTP concerns (routing, response codes, request parsing) from
    business logic (the pipeline) keeps each layer testable independently.
    You can test the Orchestrator without HTTP. You can test the routes
    without real Google APIs (using dependency overrides).

WHAT THIS FILE DOES:
    - Define URL paths and HTTP methods
    - Inject the Orchestrator via Depends()
    - Call the appropriate method
    - Return the result (FastAPI serializes it to JSON)

WHAT THIS FILE DOES NOT DO:
    - No try/except blocks — the global exception handler in main.py handles errors
    - No business logic — the Orchestrator handles that
    - No client creation — dependencies.py handles that
    - No JSONResponse or HTTPException construction for domain errors

WHY NO TRY/EXCEPT IN THE TRIGGER ENDPOINT:
    You might expect the trigger endpoint to catch exceptions. It doesn't.
    Here's why:

    main.py registers this handler:
        app.add_exception_handler(DataEntryAgentException, data_entry_exception_handler)

    FastAPI calls this handler automatically when any route raises a
    DataEntryAgentException (or subclass). The handler already knows the
    right status code from the exception type. Adding try/except in the
    router would only duplicate that logic — and would convert specific
    errors (502 GmailServiceError) into generic 500s.

    The only try/except that makes sense in a route is for health checks,
    where we intentionally probe services and expect them to fail gracefully.
"""

import logging
from typing import Callable

from fastapi import APIRouter, Depends

from src.core.dependencies import get_orchestrator
from src.service.gmail_service import get_gmail_service
from src.service.vision_service import get_vision_service
from src.service.gemini_service import get_gemini_service
from src.service.sheets_service import get_sheets_service
from src.schema.pipeline import PipelineResult, HealthStatusResponse, ServiceHealth
from src.service.orchestrator import DataEntryOrchestrator

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/agent",
    tags=["Data Entry Agent"],
)


@router.post("/trigger", response_model=PipelineResult)
def trigger_pipeline(
    orchestrator: DataEntryOrchestrator = Depends(get_orchestrator),
) -> PipelineResult:
    """
    Trigger the automated inbox scan and data entry pipeline.

    WHAT HAPPENS:
    1. FastAPI resolves Depends(get_orchestrator) → builds/returns Orchestrator
    2. orchestrator.process_inbox() runs the full Gmail→Vision→Gemini→Sheets flow
    3. FastAPI serializes the PipelineResult to JSON and returns HTTP 200

    IF AN ERROR OCCURS:
        A DataEntryAgentException bubbles up to the global handler in main.py,
        which returns the appropriate HTTP status code (502 for Gmail errors,
        500 for extraction errors, etc.).
    """
    logger.info("POST /api/v1/agent/trigger called.")
    return orchestrator.process_inbox()


@router.get("/health", response_model=HealthStatusResponse)
def check_health() -> HealthStatusResponse:
    """
    Check the connectivity and readiness of each pipeline service.

    DESIGN NOTE:
        This endpoint intentionally uses try/except — because its job IS to
        probe whether services are available and return a graceful status,
        even if they are not. This is the ONE case where catching errors
        in the router is correct.

        We do NOT use Depends(get_orchestrator) here because we want to check
        each service independently, and because Depends would raise an exception
        if any service fails (returning a 5xx instead of a health status).

    WHAT COMES OUT:
        HTTP 200 always (even if services are unhealthy).
        The response body shows which services are HEALTHY vs UNHEALTHY.
    """
    service_checks = [
        ("Gmail API", get_gmail_service),
        ("Vision OCR", get_vision_service),
        ("Gemini Extraction", get_gemini_service),
        ("Google Sheets", get_sheets_service),
    ]

    service_statuses = [
        _probe_service(name, getter)
        for name, getter in service_checks
    ]

    overall = "ready" if all(s.status == "HEALTHY" for s in service_statuses) else "degraded"

    return HealthStatusResponse(status=overall, services=service_statuses)


# ------------------------------------------------------------------
# Private helper
# ------------------------------------------------------------------

def _probe_service(name: str, getter: Callable) -> ServiceHealth:
    """
    Try to get a service instance and return a ServiceHealth status.

    If the service getter succeeds → HEALTHY.
    If it raises any exception → UNHEALTHY, with the error message as details.

    WHY A SEPARATE FUNCTION:
        The health check loop is then a clean one-liner per service.
        The try/except logic is defined once, not repeated for each service.
    """
    try:
        getter()
        return ServiceHealth(service_name=name, status="HEALTHY")
    except Exception as exc:
        return ServiceHealth(
            service_name=name,
            status="UNHEALTHY",
            details=str(exc),
        )
