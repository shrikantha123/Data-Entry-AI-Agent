"""
Google Sheets Service
=====================

PURPOSE:
    Appends a validated InvoiceData record as a new row in the configured
    Google Spreadsheet. This is the final step of the pipeline.

WHY THIS EXISTS:
    Separates the "writing data to a spreadsheet" concern from everything else.
    The rest of the application doesn't need to know about gspread, row formats,
    or header initialization.

WHO CREATES IT:
    core/dependencies.py — authenticates with gspread, opens the target
    spreadsheet and worksheet, then passes the Worksheet object directly to
    SheetsService(worksheet). This service does not manage credentials.

WHO CALLS IT:
    DataEntryOrchestrator (orchestrator.py)

WHAT ENTERS:
    append_invoice(invoice: InvoiceData)

WHAT COMES OUT:
    None — this is a pure side-effect operation. The row is written to Sheets.

ERRORS:
    SheetsServiceError — raised if gspread operations fail.

DESIGN NOTE — Why accept a Worksheet, not a Client?
    We inject the Worksheet directly (not the gspread.Client) because the
    service only ever works with one specific sheet. The selection logic
    (which spreadsheet? which tab?) lives in dependencies.py where it belongs,
    not inside this service.
"""

import logging
from functools import lru_cache
from pathlib import Path
from typing import List

import gspread
from google.oauth2.credentials import Credentials

from src.core.config import settings
from src.schema.invoice import InvoiceData
from src.exception.custom_exceptions import SheetsServiceError

logger = logging.getLogger(__name__)

# The column order in the spreadsheet.
# This list drives both header initialization and row value ordering.
# If you add a field to InvoiceData, add the column header here and update
# _invoice_to_row() below. One change in two places — intentionally minimal.
_COLUMN_HEADERS: List[str] = [
    "Invoice Number",
    "Invoice Date",
    "Vendor Name",
    "Customer Name",
    "Item Description",
    "Quantity",
    "Unit Price",
    "Tax Amount",
    "Total Amount",
    "Currency",
]


class SheetsService:
    """
    Thin wrapper around a gspread Worksheet for invoice row operations.

    The `worksheet` parameter is a gspread.Worksheet object opened by
    dependencies.py. This service does not open spreadsheets or authenticate.
    """

    def __init__(self, worksheet: gspread.Worksheet) -> None:
        self.worksheet = worksheet

    def append_invoice(self, invoice: InvoiceData) -> None:
        """
        Write one InvoiceData record as a new row at the bottom of the sheet.

        This method first ensures the header row exists (idempotent), then
        appends the data row anchored to column A.

        WHAT ENTERS:  An InvoiceData Pydantic model
        WHAT COMES OUT: None (side effect: one new row in the spreadsheet)
        ERRORS: Raises SheetsServiceError if any gspread operation fails.
        """
        try:
            _ensure_headers(self.worksheet, _COLUMN_HEADERS)
            row = _invoice_to_row(invoice)
            # table_range='A1' tells gspread to anchor the append at column A,
            # so data never starts mid-sheet regardless of previous sheet state.
            self.worksheet.append_row(row, value_input_option="RAW", table_range="A1")
            logger.info(
                "Appended invoice #%s to Google Sheet '%s'.",
                invoice.invoice_number, self.worksheet.title,
            )
        except SheetsServiceError:
            # Already a domain exception — let it propagate as-is.
            raise
        except Exception as exc:
            raise SheetsServiceError(
                f"Failed to append invoice #{invoice.invoice_number} to Google Sheets."
            ) from exc


# ------------------------------------------------------------------
# Pure module-level helpers
# ------------------------------------------------------------------

def _ensure_headers(worksheet: gspread.Worksheet, headers: List[str]) -> None:
    """
    Write the header row to row 1 if it is missing or incorrect.

    Reads the current row 1 and compares it to the expected headers.
    If they already match exactly, nothing is written (idempotent).
    If they don't match — whether because the sheet is empty, row 1 has
    stale 0s, or row 1 has the wrong columns — the correct header row
    is written to A1.

    WHY NOT JUST CHECK IF SHEET IS EMPTY:
        The old check (`if not existing_rows`) only wrote headers when the
        sheet had zero rows. If the sheet had leftover data (e.g. stale
        numbers in row 1), headers were silently skipped, leaving 0s in
        the header row. This fix compares the actual row 1 content.

    ERRORS: Raises SheetsServiceError if gspread fails.
    """
    try:
        row1 = worksheet.row_values(1)   # Returns [] if sheet is empty
        if row1 == headers:
            return  # Headers already correct — nothing to do.
        # Write the correct header row directly to A1.
        worksheet.update("A1", [headers])
        logger.info("Wrote header row to sheet '%s'.", worksheet.title)
    except Exception as exc:
        raise SheetsServiceError("Failed to check or initialize sheet headers.") from exc


def _invoice_to_row(invoice: InvoiceData) -> List:
    """
    Convert an InvoiceData model into a flat list of values for gspread.

    WHY A SEPARATE FUNCTION:
        The mapping from invoice fields → row columns is explicit and centralized.
        If you change InvoiceData fields, you only update this function.
        If you want to test the row format, you test this function in isolation.

    The order of values MUST match the order of _COLUMN_HEADERS.
    """
    return [
        invoice.invoice_number,
        invoice.invoice_date,
        invoice.vendor_name,
        invoice.customer_name,
        invoice.item_description,
        invoice.quantity,
        invoice.unit_price,
        invoice.tax_amount,
        invoice.total_amount,
        invoice.currency,
    ]


# ==============================================================================
# DEPENDENCY INJECTION (FACTORY)
# ==============================================================================

@lru_cache(maxsize=1)
def get_sheets_service() -> SheetsService:
    """
    Build a SheetsService backed by an authenticated gspread Worksheet.

    Tries OAuth (token.json) first, falls back to service account credentials.

    ERRORS: Raises SheetsServiceError if no credentials work or the spreadsheet
            ID is not configured.
    """
    logger.info("Building Google Sheets service client (runs once).")
    gspread_client = _authenticate_gspread()
    worksheet = _open_worksheet(gspread_client)
    return SheetsService(worksheet)


def _authenticate_gspread() -> gspread.Client:
    """
    Authenticate with the Google Sheets API using Service Account or OAuth.

    Tries service account JSON file first. Falls back to OAuth token if service
    account is not available.

    ERRORS: Raises SheetsServiceError if neither method succeeds.
    """
    app_creds_path = Path(settings.google_application_credentials)
    if app_creds_path.exists():
        try:
            client = gspread.service_account(filename=str(app_creds_path))
            logger.info("Google Sheets authenticated via service account.")
            return client
        except Exception as exc:
            logger.warning("Service account auth for Sheets failed: %s. Trying OAuth.", exc)

    token_path = Path(settings.gmail_token_file)
    if token_path.exists():
        try:
            creds = Credentials.from_authorized_user_file(
                str(token_path), scopes=settings.google_sheets_scopes
            )
            logger.info("Google Sheets authenticated via OAuth token.")
            return gspread.authorize(creds)
        except Exception as exc:
            logger.warning("OAuth auth for Sheets failed: %s", exc)

    raise SheetsServiceError(
        "Google Sheets authentication failed. "
        "No valid service account credentials or OAuth token found."
    )


def _open_worksheet(gspread_client: gspread.Client) -> gspread.Worksheet:
    """
    Open the target spreadsheet and return the configured worksheet tab.

    Falls back to the first sheet if the named tab doesn't exist.

    ERRORS: Raises SheetsServiceError if spreadsheet ID is missing or the
            spreadsheet cannot be opened.
    """
    if not settings.google_spreadsheet_id:
        raise SheetsServiceError(
            "GOOGLE_SPREADSHEET_ID is not set. Add it to your .env file."
        )
    try:
        spreadsheet = gspread_client.open_by_key(settings.google_spreadsheet_id)
        try:
            worksheet = spreadsheet.worksheet(settings.google_sheet_name)
            logger.info("Opened worksheet '%s'.", settings.google_sheet_name)
            return worksheet
        except gspread.WorksheetNotFound:
            logger.warning(
                "Worksheet '%s' not found. Using first sheet.",
                settings.google_sheet_name,
            )
            return spreadsheet.sheet1
    except SheetsServiceError:
        raise
    except Exception as exc:
        raise SheetsServiceError(
            f"error ban gaya Failed to open spreadsheet with ID  {settings.google_spreadsheet_id}  {exc}."
        ) from exc
