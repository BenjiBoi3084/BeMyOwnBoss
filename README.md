# Be My Own Boss

A private, easy-to-use dashboard that runs on your own computer to track gig-delivery earnings (built for Walmart Spark), business expenses, receipts, and weekly mileage — with charts, tax-ready Excel exports, and one-click `.zip` backups.

Everything stays **100% on your computer** (no accounts, no cloud subscriptions, no data shared online).

---

## Step-by-Step Setup Guide (No Coding Experience Needed!)

Follow these three steps once to get started. You do **not** need a GitHub account or any programming experience.

### Step 1: Download the Files
1. On this GitHub page, click the green **`<> Code`** button near the top right.
2. Click **Download ZIP**.
3. Open your **Downloads** folder and **unzip (extract)** the file:
   - **Windows:** Right-click `BeMyOwnBoss-main.zip` → click **Extract All...** → click **Extract**.
   - **Mac:** Double-click `BeMyOwnBoss-main.zip` to unzip it.
4. *(Recommended)* Move the extracted `BeMyOwnBoss-main` folder somewhere easy to find, like your **Documents** folder.

### Step 2: Install Python (One-Time Setup)
This dashboard runs on Python (free from python.org).

- **Windows:**
  1. Go to https://www.python.org/downloads/ and click the big yellow **Download Python** button.
  2. Open the downloaded installer.
  3. **IMPORTANT:** Before clicking *Install Now*, check the box at the bottom that says **`Add python.exe to PATH`**.
  4. Click **Install Now** and wait for it to finish.
- **Mac:**
  - Most Macs already have `python3` available (if prompted to install Command Line Developer Tools the first time, click **Install**), or you can download the macOS installer from https://www.python.org/downloads/.

### Step 3: Start the Dashboard
- **Windows:**
  1. Open your `BeMyOwnBoss-main` folder.
  2. Double-click **`launch_dashboard.bat`**.
     - *(If Windows Defender shows "Windows protected your PC", click **More info** → **Run anyway**.)*
  3. The very first time you run it, a black window will install the required packages (this takes about 1 minute and needs an internet connection).
  4. Your web browser will automatically open the dashboard at `http://127.0.0.1:5050`!
  - **Optional Desktop Shortcut (Windows):** Right-click `create_desktop_shortcut.ps1` → **Run with PowerShell** to put a shortcut icon right on your Desktop.

- **Mac:**
  1. Open the **Terminal** app (press `Cmd + Space`, type `Terminal`, and press Enter).
  2. Type `bash ` (with a space after `bash`), drag `launch_dashboard.sh` from your folder into the Terminal window, and press **Enter**.
  3. The first run installs the required packages automatically, then opens `http://127.0.0.1:5050` in your browser!

> **Keeping it open & closing it:** Leave the small terminal/command window open while you use the dashboard. When you're done, just close that window — all your numbers are saved automatically in the `data/` folder inside `BeMyOwnBoss-main`.

---

## How to Use the Dashboard

- **Import Spark Earnings:** Export your `.xlsx` earnings report from the Spark Driver portal, choose it in the top-right bar, and click **Import Spark .xlsx**. Uploading overlapping dates is safe — duplicates are skipped automatically.
- **Log Expenses & Receipts:** Enter fuel, maintenance, equipment, insurance (or create your own category), and optionally attach a photo or PDF of your receipt.
- **Log Manual Income:** Add cash tips or other earnings anytime.
- **Log Weekly Mileage (Sundays):** Enter your end-of-week odometer reading (Start Odometer auto-fills after your first week!) or toggle to **Weekly Miles**, choose your commute percentage in 5% increments (defaults to 15%), and save. Estimated IRS standard mileage deductions are tracked separately from Net Profit so you can compare standard mileage vs. actual vehicle expenses at tax time.
- **Export for Taxes (`.xlsx`):** Click **Export for Taxes (.xlsx)** to download a formatted Excel workbook with `All Expenses`, `Tax Summary`, and `Weekly Mileage` tabs.
- **Backup & New Year Reset:** Click the `☰` menu in the top right to download a full `.zip` backup of all data and receipts, or clear data for a new tax year (an automatic safety backup is saved in `backups/` first).

---

## Features Overview
- **Spark Earnings Import**: Automatic header detection, category normalization (`Delivery`, `Tips`, `Incentives`, `Other`), and SHA-1 deduplication across uploads.
- **Expenses & Receipts**: Track business expenses with optional custom categories and local receipt storage.
- **Weekly Mileage Tracking**: Odometer or direct whole-mile entry, selectable commute percentage (`0%`–`100%` in `5%` increments), stacked Business vs. Commute trend chart, and date-aware IRS standard business mileage rates.
- **Tax Export & Backups**: Multi-sheet Excel export and `.zip` backups.

## Optional Configuration (Advanced)
Settings live in `src/config.py` and support optional environment variables:
- `HOST` (default: `127.0.0.1`)
- `PORT` (default: `5050`)
- `RECEIPTS_DIR` (default: `<project>/receipts`)

> **Privacy note:** `data/`, `receipts/`, and `backups/` are excluded in `.gitignore` so personal financial records stay local and are never committed to Git.

> **Disclaimer:** This is a personal project provided as-is under the MIT License. Use at your own risk and always verify tax figures with a qualified tax professional.

## Credits
Built with assistance from Google Gemini (Antigravity).
