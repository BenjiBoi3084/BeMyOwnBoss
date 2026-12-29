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

# Categories for income entries (manual and imported)
INCOME_CATEGORIES = [
    "Delivery",
    "Tips",
    "Incentives",
    "Other",
]

# Paths
RECEIPTS_DIR = os.environ.get("RECEIPTS_DIR") or os.path.join(PROJECT_ROOT, "receipts")
DATA_DIR = os.path.join(PROJECT_ROOT, "data")
BACKUPS_DIR = os.path.join(PROJECT_ROOT, "backups")
EXPENSES_CSV = os.path.join(DATA_DIR, "expenses.csv")
INCOME_CSV = os.path.join(DATA_DIR, "income.csv")
IMPORTED_INCOME_CSV = os.path.join(DATA_DIR, "imported_income.csv")
DAILY_HOURS_CSV = os.path.join(DATA_DIR, "daily_hours.csv")
MILEAGE_CSV = os.path.join(DATA_DIR, "mileage.csv")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
RECEIPT_QUEUE_DIR = os.path.join(DATA_DIR, "receipt_queue")
BULK_SCAN_STATE_FILE = os.path.join(DATA_DIR, "bulk_scan_state.json")
UPLOADED_EARNINGS_FILE = os.path.join(DATA_DIR, "spark_earnings.xlsx")

# Optional Gemini Vision model for receipt scanning (used only when an API key is configured)
GEMINI_MODEL = "gemini-helium"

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
