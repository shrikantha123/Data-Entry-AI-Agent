"""
Custom Exception Hierarchy & FastAPI Exception Handler
======================================================

CONCEPT: Why do we need a custom exception hierarchy?
------------------------------------------------------
Python has built-in exceptions like ValueError or RuntimeError, but they carry
no meaning about *where* the problem occurred or *what HTTP status code* should
be returned to the API caller.

We define our own exceptions so that:
1. The caller knows *which service* failed, not just *that* something failed.
2. Each exception type carries the right HTTP status code automatically.
3. The FastAPI global handler can convert any domain error → HTTP response
   without needing try/except in every route handler.

HOW THE ERROR FLOW WORKS:
--------------------------
Gmail API error
  → GmailService catches it
  → raises GmailServiceError (status_code=502)
    → Orchestrator does NOT catch it (it bubbles up)
      → Router does NOT catch it (it bubbles up)
        → FastAPI calls data_entry_exception_handler()
          → Returns JSONResponse with status_code=502

The "raise X from exc" pattern:
--------------------------------
When we catch a low-level error and raise a higher-level one, we use:

    raise GmailServiceError("...") from exc

This attaches the original exception as the "cause". When you read a traceback,
Python prints both — your custom message AND the original error. This preserves
the full diagnostic chain without losing information.

Without "from exc":
    GmailServiceError: Failed to fetch messages: ...
    (original cause is hidden)

With "from exc":
    GmailServiceError: Failed to fetch messages: ...
    The above exception was the direct cause of the following exception:
    HttpError 403: ...
"""

from typing import Optional, Any, Dict
from fastapi import Request
from fastapi.responses import JSONResponse


# ==============================================================================
# BASE EXCEPTION
# ==============================================================================

class DataEntryAgentException(Exception):
    """
    Base exception for all errors in this application.

    WHY THIS EXISTS:
        All our custom exceptions inherit from this one class.
        This lets the FastAPI exception handler register a single handler
        that catches any domain error — regardless of which service raised it.

    WHAT IT CARRIES:
        message     — human-readable description of the error
        status_code — the HTTP status code to return (e.g. 502, 500)
        error_code  — a machine-readable string code (e.g. "GMAIL_SERVICE_ERROR")
        details     — optional dict with extra context

    WHO CATCHES IT:
        The global FastAPI exception handler in main.py.
    """

    def __init__(
        self,
        message: str,
        status_code: int = 500,
        error_code: str = "AGENT_ERROR",
        details: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        self.details = details or {}


# ==============================================================================
# SERVICE-SPECIFIC EXCEPTIONS
# ==============================================================================

class GmailServiceError(DataEntryAgentException):
    """
    Raised when a Gmail API operation fails.

    WHO RAISES IT:  GmailService (gmail_service.py)
    WHO CATCHES IT: FastAPI global exception handler
    STATUS CODE:    502 Bad Gateway — because Gmail is an external upstream service
    """

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(
            message=message,
            status_code=502,
            error_code="GMAIL_SERVICE_ERROR",
            details=details,
        )


class VisionOCRError(DataEntryAgentException):
    """
    Raised when a Cloud Vision OCR operation fails.

    WHO RAISES IT:  VisionOCRService (vision_service.py)
    WHO CATCHES IT: FastAPI global exception handler (or Orchestrator per-email handler)
    STATUS CODE:    500 Internal Server Error
    """

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(
            message=message,
            status_code=500,
            error_code="VISION_OCR_ERROR",
            details=details,
        )


class GeminiExtractionError(DataEntryAgentException):
    """
    Raised when Gemini AI extraction fails.

    WHO RAISES IT:  GeminiExtractionService (gemini_service.py)
    WHO CATCHES IT: FastAPI global exception handler (or Orchestrator per-email handler)
    STATUS CODE:    500 Internal Server Error
    """

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(
            message=message,
            status_code=500,
            error_code="GEMINI_EXTRACTION_ERROR",
            details=details,
        )


class SheetsServiceError(DataEntryAgentException):
    """
    Raised when a Google Sheets API operation fails.

    WHO RAISES IT:  SheetsService (sheets_service.py)
    WHO CATCHES IT: FastAPI global exception handler (or Orchestrator per-email handler)
    STATUS CODE:    502 Bad Gateway — Google Sheets is an external upstream service
    """

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(
            message=message,
            status_code=502,
            error_code="SHEETS_SERVICE_ERROR",
            details=details,
        )


class OrchestratorError(DataEntryAgentException):
    """
    Raised when the pipeline fails for a reason that isn't specific to one service.
    Example: Gmail is not configured at all, so the pipeline cannot even start.

    WHO RAISES IT:  DataEntryOrchestrator (orchestrator.py)
    WHO CATCHES IT: FastAPI global exception handler
    STATUS CODE:    500 Internal Server Error
    """

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(
            message=message,
            status_code=500,
            error_code="ORCHESTRATOR_ERROR",
            details=details,
        )


# ==============================================================================
# FASTAPI EXCEPTION HANDLER
# ==============================================================================

async def data_entry_exception_handler(
    request: Request,
    exc: DataEntryAgentException,
) -> JSONResponse:
    """
    PURPOSE:
        Converts any DataEntryAgentException (or subclass) into a proper HTTP response.

    WHY THIS EXISTS:
        Without this handler, FastAPI would return a generic 500 error for any
        unhandled exception. With this handler, each exception type already carries
        its correct status_code (502, 500, etc.), so the HTTP response is automatic.

    WHO CALLS IT:
        FastAPI itself — whenever a DataEntryAgentException bubbles up through
        a route handler without being caught. Registered in main.py via:
            app.add_exception_handler(DataEntryAgentException, data_entry_exception_handler)

    WHAT ENTERS:
        request — the FastAPI Request object (we don't use it here, but FastAPI requires it)
        exc     — the DataEntryAgentException that was raised

    WHAT COMES OUT:
        A JSONResponse with the correct status code and structured error body.

    EXAMPLE OUTPUT:
        HTTP 502
        {
            "status": "error",
            "error_code": "GMAIL_SERVICE_ERROR",
            "message": "Failed to fetch messages from Gmail.",
            "details": {}
        }
    """
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "status": "error",
            "error_code": exc.error_code,
            "message": exc.message,
            "details": exc.details,
        },
    )
