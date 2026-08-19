"""
FastAPI Application Entry Point
================================

PURPOSE:
    Creates the FastAPI application, wires everything together, and starts
    the server. This is the top of the dependency chain — everything flows
    downward from here.

WHAT THIS FILE DOES (and only this):
    1. Create the FastAPI app instance
    2. Register the global exception handler
    3. Mount the router
    4. Define the root health endpoint
    5. Run uvicorn when executed directly

WHAT THIS FILE DOES NOT DO:
    - No business logic
    - No service creation (that's dependencies.py)
    - No database setup
    - No complex configuration

THE GLOBAL EXCEPTION HANDLER:
    This single line is what makes the entire error flow work cleanly:

        app.add_exception_handler(DataEntryAgentException, data_entry_exception_handler)

    It tells FastAPI: "If any route handler raises a DataEntryAgentException
    (or any subclass of it), call data_entry_exception_handler() instead of
    returning a generic 500."

    Because of this, NO route handler needs a try/except for domain errors.
    The error hierarchy (GmailServiceError → 502, VisionOCRError → 500, etc.)
    is honored automatically.

ERROR FLOW REMINDER:
    GmailService raises GmailServiceError
      → Orchestrator does not catch it (bubbles up)
        → Router does not catch it (bubbles up)
          → FastAPI calls data_entry_exception_handler()
            → Returns JSONResponse(status_code=502, ...)
"""

import logging

import uvicorn
from fastapi import FastAPI

from src.exception.custom_exceptions import DataEntryAgentException, data_entry_exception_handler
from src.router.agent_router import router as agent_router

from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
import os

# Configure logging once, at the application entry point.
# Every logger.getLogger(__name__) call across the codebase will use this config.
# This setup logs to BOTH the console and a file called 'agent.log'.
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    handlers=[
        logging.FileHandler("agent.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)


# ------------------------------------------------------------------
# Application factory
# ------------------------------------------------------------------

app = FastAPI(
    title="Data Entry AI Agent",
    description=(
        "Automated pipeline: Gmail inbox → Vision OCR → Gemini extraction → Google Sheets."
    ),
    version="2.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

# Enable CORS for frontend clients
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register the global exception handler.
app.add_exception_handler(DataEntryAgentException, data_entry_exception_handler)

# Mount the agent router at /api/v1/agent/...
app.include_router(agent_router)

# Serve static dashboard UI
static_dir = os.path.join(os.path.dirname(__file__), "static")
if not os.path.exists(static_dir):
    os.makedirs(static_dir, exist_ok=True)

app.mount("/static", StaticFiles(directory=static_dir), name="static")

@app.get("/dashboard", include_in_schema=False)
def serve_dashboard():
    return FileResponse(os.path.join(static_dir, "index.html"))



# ------------------------------------------------------------------
# Root endpoint
# ------------------------------------------------------------------

@app.get("/", tags=["Status"])
def root() -> dict:
    """
    Root endpoint — confirms the application is online and shows key URLs.
    """
    return {
        "app": "Data Entry AI Agent",
        "version": "2.0.0",
        "status": "online",
        "docs": "/docs",
        "health": "/api/v1/agent/health",
        "trigger": "/api/v1/agent/trigger",
    }


# ------------------------------------------------------------------
# Run with uvicorn (only when executing this file directly)
# ------------------------------------------------------------------

if __name__ == "__main__":
    logger.info("Starting Data Entry Agent on http://0.0.0.0:8000")
    uvicorn.run("src.main:app", host="0.0.0.0", port=8000, reload=True)
