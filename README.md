# Be My Own Boss

A local Flask dashboard for gig-delivery drivers (built for Walmart Spark) to track earnings, business expenses, receipts, and weekly mileage, with Plotly charts, tax-ready Excel exports, and `.zip` backups.

## Features
- **Spark Earnings Import**: Upload Walmart Spark `.xlsx` exports with automatic header detection, category normalization (`Delivery`, `Tips`, `Incentives`, `Other`), and SHA-1 deduplication across uploads.
- **Expenses & Receipts**: Log business expenses (`Fuel`, `Maintenance`, `Equipment`, `Insurance`, or custom categories) with optional receipt file attachments.
- **Manual Income**: Log ad-hoc income or cash tips separately from Spark imports.
- **Weekly Mileage Tracking**: Log whole-number Sunday mileage totals with a selectable commute percentage (`0%`–`100%` in `5%` increments), optional notes, a stacked Business vs. Commute trend chart, and date-aware IRS standard business mileage deduction estimates (kept separate from Net Profit so you can compare standard mileage vs. actual vehicle expenses at tax time).
- **Tax Export & Backups**:
  - Export a formatted multi-sheet Excel workbook (`All Expenses`, `Tax Summary`, `Weekly Mileage`).
  - Download/save full `.zip` backups or clear data for a new tax year (with an automatic pre-clear safety backup).

## Quick Start

### macOS / Linux
```bash
./launch_dashboard.sh
```
Open `http://127.0.0.1:5050` in your browser.

### Windows
Double-click `launch_dashboard.bat` or run:
```bat
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python src\app.py
```

## Configuration
Settings live in `src/config.py` and support optional environment variables:
- `HOST` (default: `127.0.0.1`)
- `PORT` (default: `5050`)
- `RECEIPTS_DIR` (default: `<project>/receipts`)

> **Privacy note:** `data/`, `receipts/`, and `backups/` are excluded in `.gitignore` so your financial records stay local and are not committed to Git.

## Credits
Built with assistance from Google Gemini (Antigravity).

