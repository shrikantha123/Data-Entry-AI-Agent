# Nexori | Data Entry AI Agent 🤖

## 📋 Project Description
Manual data entry of invoices and receipts from emails is slow, repetitive, and prone to typing errors. 

**Nexori** solves this by automating the entire flow. It monitors your inbox for attachments, extracts their text, uses AI to parse them into structured fields, and saves the data directly into a Google Sheet with zero manual effort.

---

## 🔄 Pipeline Flow

The agent runs as a sequential 4-stage pipeline:

```text
[ Gmail Scan ] ───> [ Vision OCR ] ───> [ Gemini Parser ] ───> [ Google Sheets ]
  Downloads unread     Extracts text        Validates and         Saves structured
  attachments          from PDFs/images     structures text       row data
```

---

## ⚡ Main Features

*   **Email Processing:** Automatically scans Gmail and downloads document attachments.
*   **Intelligent Text Extraction:** Digitizes document contents from both PDF pages and scanned images.
*   **AI-Powered Parsing:** Uses Gemini to convert unstructured OCR text into a validated JSON schema.
*   **Automatic Spreadsheet Logging:** Synchronizes structured records directly to Google Sheets columns.
*   **Monitoring Dashboard:** Provides an interactive web UI to manually trigger runs, track execution steps in real time, and view document previews.

---

## 📊 Data Entry Example

### Raw Document Text (Input)
```text
TechNova Solutions Ltd.
Date: 2026-08-19
Invoice #: INV-2026-00125
Client: ABC Business Services
Services: AI Automation Setup (Qty: 2, Unit Price: $500.00)
Tax: $180.00
Grand Total: $1,180.00 USD
```

### Google Sheets Column Output (Output)
| Invoice Number | Invoice Date | Vendor Name | Customer Name | Item Description | Quantity | Unit Price | Tax Amount | Total Amount | Currency |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `INV-2026-00125` | `2026-08-19` | `TechNova Solutions` | `ABC Business Services` | `AI Automation Setup` | `2` | `500.00` | `180.00` | `1180.00` | `USD` |

---

## 📁 Directory Structure

```text
├── credentials/                 # API keys & authorization files
│   ├── client_secret.json       # Gmail API credentials
│   ├── token.json               # Saved Gmail OAuth session
│   └── google_vision_credentials.json  # GCP Vision service account
│
├── src/
│   ├── core/                    # Core configuration and dependencies
│   ├── service/                 # Integration handlers (Gmail, Vision, Gemini, Sheets)
│   ├── static/                  # Dashboard web assets (HTML/CSS/JS)
│   └── main.py                  # API entry point & server runner
│
├── .env.example                 # Configuration environment template
└── requirements.txt             # Project Python dependencies
```

---

## 🚀 Setup & Execution Guide

### 1. Installation
Ensure Python 3.10+ is installed on your system.

```powershell
# Create and activate virtual environment
python -m venv .venv
.venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

### 2. Add Credentials
Place your Google credential JSON files inside the `/credentials` folder using the exact filenames shown in the **Directory Structure** above.

### 3. Run the Server
```powershell
python -m src.main
```
Open **[http://localhost:8000/dashboard](http://localhost:8000/dashboard)** in your browser to run the agent and view the execution flow.
