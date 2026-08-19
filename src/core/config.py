"""
Core Configuration
==================

PURPOSE:
    Loads all application settings from environment variables and the .env file.
    Provides a single, typed, validated configuration object used across the app.

WHY THIS EXISTS:
    Without this, every file would call os.getenv("GEMINI_API_KEY") independently,
    with no validation, no defaults, and no single source of truth.
    pydantic-settings reads the .env file and validates types automatically.
    If GEMINI_API_KEY is missing, you find out at startup — not buried in a
    runtime error when the first request arrives.

WHO USES IT:
    Primarily core/dependencies.py, which reads settings to build API clients.
    Services themselves do NOT import settings directly — they receive already-
    configured clients. This makes services easier to test.

    settings is imported as a module-level singleton. Since Settings is a
    pydantic BaseSettings object, it reads the .env file once and is immutable.
"""

from pathlib import Path
from typing import List
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # ------------------------------------------------------------------
    # External API Keys & IDs
    # ------------------------------------------------------------------
    gemini_api_key: str = ""
    google_spreadsheet_id: str = ""
    google_sheet_name: str = "Sheet1"

    # ------------------------------------------------------------------
    # Gemini Model
    # ------------------------------------------------------------------
    gemini_model_name: str = "gemini-2.5-flash"

    # ------------------------------------------------------------------
    # Gemini Retry (rate-limit / 429 handling)
    # ------------------------------------------------------------------
    # How many times to retry a Gemini call that fails with a 429.
    gemini_max_retries: int = 5
    # Seconds to wait before the first retry. Each subsequent retry
    # doubles this value (exponential backoff with jitter).
    gemini_retry_initial_delay: float = 2.0

    # ------------------------------------------------------------------
    # Gmail
    # ------------------------------------------------------------------
    gmail_search_query: str = "is:unread has:attachment"
    # Port for the OAuth local server callback.
    # Must NOT be 8000 (that's where uvicorn runs).
    # Also registered as an authorized redirect URI in Google Cloud Console.
    gmail_oauth_port: int = 8080

    # ------------------------------------------------------------------
    # Credential File Paths
    # ------------------------------------------------------------------
    gmail_client_secret_file: Path = Path("credentials/client_secret.json")
    gmail_token_file: Path = Path("credentials/token.json")
    google_application_credentials: Path = Path("credentials/google_vision_credentials.json")

    # ------------------------------------------------------------------
    # OAuth Scopes
    # ------------------------------------------------------------------
    gmail_scopes: List[str] = [
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/gmail.modify",
    ]
    google_sheets_scopes: List[str] = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]

    # ------------------------------------------------------------------
    # Polling
    # ------------------------------------------------------------------
    check_interval_seconds: int = 60

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "extra": "ignore",
    }


# Module-level singleton — created once when the module is first imported.
settings = Settings()
