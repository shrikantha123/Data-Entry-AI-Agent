"""
Invoice Data Schema
===================

PURPOSE:
    Represents the structured business data extracted from a document.
    This is what we extract FROM an invoice/document — the actual content.

WHY THIS EXISTS:
    Without a schema, extracted data is just a raw dictionary with string keys.
    You can't type-check it, you don't know what fields are required, and you
    can't validate that the data makes sense (e.g., total_amount is a number).

    Pydantic validates data on creation. If Gemini returns bad JSON, Pydantic
    raises a ValidationError immediately — you find out right away instead of
    silently writing garbage to Google Sheets.

WHO CREATES IT:
    GeminiExtractionService.extract_invoice() — Pydantic parses Gemini's JSON
    response directly into this model.

WHO USES IT:
    - GeminiExtractionService returns it
    - SheetsService receives it and maps fields to sheet columns
    - Orchestrator passes it between Gemini and Sheets

WHAT ENTERS:  Raw JSON from Gemini API response
WHAT COMES OUT: A validated InvoiceData object with typed fields
"""

from pydantic import BaseModel, Field


class InvoiceData(BaseModel):
    """
    Structured representation of extracted invoice/document data.

    Every field has a default so that Gemini can return partial data
    without causing a validation failure. Required fields (invoice_number,
    invoice_date, vendor_name, customer_name) will show "" if not found —
    that's intentional so we still record what we could extract.
    """

    invoice_number: str = Field(default="", description="Unique invoice number or document identifier")
    invoice_date: str = Field(default="", description="Date of the invoice (YYYY-MM-DD format if possible)")
    vendor_name: str = Field(default="", description="Name of the seller, vendor, or issuing company")
    customer_name: str = Field(default="", description="Name of the client, customer, or billed recipient")
    item_description: str = Field(default="", description="Summary of products or services billed")
    quantity: int = Field(default=1, description="Total quantity of items")
    unit_price: float = Field(default=0.0, description="Unit price per item")
    tax_amount: float = Field(default=0.0, description="Tax or GST amount")
    total_amount: float = Field(default=0.0, description="Total amount payable including tax")
    currency: str = Field(default="USD", description="Currency code (e.g. USD, EUR, INR)")
