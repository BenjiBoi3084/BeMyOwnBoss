import os

# Project Configuration for "Be My Own Boss"

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Categories for expenses
EXPENSE_CATEGORIES = [
    "Fuel",
    "Maintenance",
    "Equipment",
    "Insurance",
]

# Categories counted as Actual Vehicle Expenses for Schedule C Standard Mileage vs. Actual comparison
VEHICLE_EXPENSE_CATEGORIES = {
    "fuel",
    "maintenance",
    "insurance",
    "gas",
    "car wash",
    "repairs",
    "tires",
    "auto",
    "vehicle",
}

# Categories for income entries (manual and imported)
INCOME_CATEGORIES = [
    "Delivery",
    "Tips",
    "Incentives",
    "Other",
]

# Tax document types for the Documents tab (1099s, W-2s, etc.)
TAX_DOC_TYPES = [
    "1099-NEC",
    "1099-K",
    "1099-MISC",
    "W-2",
    "1098 / Interest",
    "Prior Year Return",
    "Other Tax Document",
]

# Paths
RECEIPTS_DIR = os.environ.get("RECEIPTS_DIR") or os.path.join(PROJECT_ROOT, "receipts")
STATEMENTS_DIR = os.environ.get("STATEMENTS_DIR") or os.path.join(PROJECT_ROOT, "statements")
TAX_DOCS_DIR = os.environ.get("TAX_DOCS_DIR") or os.path.join(PROJECT_ROOT, "tax_documents")
DATA_DIR = os.path.join(PROJECT_ROOT, "data")
BACKUPS_DIR = os.path.join(PROJECT_ROOT, "backups")
EXPENSES_CSV = os.path.join(DATA_DIR, "expenses.csv")
INCOME_CSV = os.path.join(DATA_DIR, "income.csv")
IMPORTED_INCOME_CSV = os.path.join(DATA_DIR, "imported_income.csv")
DAILY_HOURS_CSV = os.path.join(DATA_DIR, "daily_hours.csv")
MILEAGE_CSV = os.path.join(DATA_DIR, "mileage.csv")
STATEMENTS_CSV = os.path.join(DATA_DIR, "bank_statements.csv")
TAX_DOCS_CSV = os.path.join(DATA_DIR, "tax_documents.csv")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
RECEIPT_QUEUE_DIR = os.path.join(DATA_DIR, "receipt_queue")
BULK_SCAN_STATE_FILE = os.path.join(DATA_DIR, "bulk_scan_state.json")
UPLOADED_EARNINGS_FILE = os.path.join(DATA_DIR, "spark_earnings.xlsx")

# Optional Gemini Vision models for receipt scanning (used only when an API key is configured)
# Ordered with highest free-tier RPD/RPM models first so bulk scans work smoothly out of the box
GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_VISION_MODELS = [
    ("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite (Recommended — 15 RPM / 500/day free)"),
    ("gemini-3.1-flash-lite", "Gemini 3.1 Flash-Lite (Fast — 15 RPM / 500/day free)"),
    ("gemini-4-hydrogen", "Gemini 4 Hydrogen (Highest Accuracy — 5 RPM / 20/day free)"),
    ("gemini-helium", "Gemini Helium (High Accuracy — 5 RPM / 20/day free)"),
    ("gemini-3.8-flash", "Gemini 3.8 Flash (Balanced — 5 RPM / 20/day free)"),
    ("gemini-3.6-flash", "Gemini 3.6 Flash (Balanced — 5 RPM / 20/day free)"),
    ("gemini-3-flash-preview", "Gemini 3 Flash (Legacy — 5 RPM / 20/day free)"),
]
GEMINI_VISION_MODEL_IDS = {model_id for model_id, _ in GEMINI_VISION_MODELS}

# Commute Settings (e.g., 0.15 for 15%)
COMMUTE_PERCENTAGE = 0.15
DEFAULT_COMMUTE_PCT = int(round(COMMUTE_PERCENTAGE * 100))
COMMUTE_PERCENTAGE_OPTIONS = list(range(0, 105, 5))

# IRS Standard Business Mileage Rates ($/mile), ordered by effective start date
# 2026 had a mid-year adjustment: $0.725 (Jan-Jun 2026), $0.76 (Jul-Dec 2026)
IRS_MILEAGE_RATES = [
    ("2026-07-01", 0.76),
    ("2026-01-01", 0.725),
    ("2025-01-01", 0.70),
    ("2024-01-01", 0.67),
]
IRS_MILEAGE_RATE = 0.76

# Legacy static dashboard path
DASHBOARD_FILE = os.path.join(PROJECT_ROOT, "dashboard.html")
