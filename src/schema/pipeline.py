"""
Pipeline & API Response Schemas
================================

PURPOSE:
    These schemas define the *shape of API responses* — what the caller of your
    FastAPI endpoints receives as JSON. They are NOT about business data (that's
    InvoiceData in invoice.py). They are about the pipeline's operational result.

WHY THIS EXISTS:
    Separating API response shapes from business data shapes lets each evolve
    independently. You might change how invoice data is extracted without changing
    the API response format, or vice versa.

    FastAPI uses these as response_model= to automatically validate and serialize
    what the route handlers return.

SCHEMAS IN THIS FILE:

    AttachmentSummary
        → A summary of one processed email attachment (no raw bytes).

    ProcessedEmailResult
        → The result of processing one email: what was found, what was extracted,
          whether it succeeded or failed.

    PipelineResult
        → The top-level response from the /trigger endpoint. Wraps all email results.

    ServiceHealth
        → Status of one service (Gmail, Vision, etc.) for the /health endpoint.

    HealthStatusResponse
        → Top-level /health endpoint response. Wraps all service statuses.
"""

from typing import List, Optional, Dict, Any
from pydantic import BaseModel


class AttachmentSummary(BaseModel):
    """
    A lightweight summary of one email attachment.
    thumbnail_b64: Optional base64-encoded JPEG of page 1 (or the full image),
                   so the frontend can display the actual document without a
                   separate download endpoint.
    """
    filename: str
    mime_type: str
    size_bytes: int
    thumbnail_b64: Optional[str] = None


class ProcessedEmailResult(BaseModel):
    """
    The result of processing one email through the full pipeline.

    status:           "SUCCESS" or "FAILED"
    error:            Set only if status is "FAILED". Contains the error message.
    extracted_records: List of dicts — one per successfully extracted invoice.
                       Using Dict[str, Any] here so the API response stays
                       flexible without tying the pipeline result to InvoiceData's shape.
    """
    message_id: str
    subject: str
    sender: str
    date: str
    attachments: List[AttachmentSummary]
    extracted_records: List[Dict[str, Any]]
    status: str
    error: Optional[str] = None


class PipelineResult(BaseModel):
    """
    The top-level result returned by POST /api/v1/agent/trigger.

    This tells the caller:
    - How many emails were found in the inbox
    - How many were successfully processed
    - The detailed result for each email
    """
    status: str
    total_messages_found: int
    total_messages_processed: int
    results: List[ProcessedEmailResult]


class ServiceHealth(BaseModel):
    """Status of one external service dependency."""
    service_name: str
    status: str                    # "HEALTHY" or "UNHEALTHY"
    details: Optional[str] = None  # Extra context or error message


class HealthStatusResponse(BaseModel):
    """Top-level response from GET /api/v1/agent/health."""
    status: str                    # "ready" or "degraded"
    services: List[ServiceHealth]
