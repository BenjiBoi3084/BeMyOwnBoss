# Be My Own Boss

A private, easy-to-use dashboard that runs on your own computer to track gig-delivery earnings (built for Walmart Spark), business expenses, receipts, and weekly mileage — with charts, tax-ready Excel exports, and one-click `.zip` backups.

Everything stays **100% on your computer** (no accounts, no cloud subscriptions, no data shared online).

## Visual Preview

![Be My Own Boss Overview Dashboard](docs/screenshots/01-overview-dashboard.png)

👉 **[See all screenshots & visual walkthrough (`SCREENSHOTS.md`)](SCREENSHOTS.md)** *(Overview, Monthly Trends, Quarterly Tax Estimator, Income, Weekly Mileage, Bulk Receipt Scanner, Bank Statements, and 7 Color Themes)*

---

## Step-by-Step Setup Guide (No Coding Experience Needed!)

Follow these three steps once to get started. You do **not** need a GitHub account or any programming experience.

### Step 1: Download the Files
1. On this GitHub page, click the green **`<> Code`** button near the top right.
2. Click **Download ZIP**.
3. Open your **Downloads** folder and **unzip (extract)** the file:
   - **Windows:** Right-click `BeMyOwnBoss-main.zip` → click **Extract All...** → click **Extract**.
   - **Mac / Linux:** Double-click `BeMyOwnBoss-main.zip` to unzip it (or run `unzip BeMyOwnBoss-main.zip` / `git clone https://github.com/BenjiBoi3084/BeMyOwnBoss.git`).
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
- **Linux:**
  - Most distributions already include `python3` (Python 3.10+ recommended; 3.9+ supported). On Ubuntu/Debian, make sure `venv` is installed (`sudo apt install python3-venv`).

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

- **Linux:**
  1. Open a terminal in your `BeMyOwnBoss` folder and run:
     ```bash
     bash launch_dashboard.sh
     ```
  2. The first run automatically creates `.venv`, installs the required packages, and opens `http://127.0.0.1:5050` in your default browser via `xdg-open`.

> **Keeping it open & closing it:** Leave the small terminal/command window open while you use the dashboard. When you're done, just close that window — all your numbers are saved automatically in the `data/` folder inside `BeMyOwnBoss-main`.

---

## How to Use the Dashboard

- **Tax Year Selector (`2026` / `2027` / `All Years`):** Switch between tax years anytime in the top right without wiping prior-year history — KPIs, charts, tables, and tax exports automatically filter to your selected year.
- **Navigation Tabs (`Overview`, `Income`, `Mileage`, `Expenses`, `Documents`):** Switch between a clean high-level **Overview** (summary KPIs, **Monthly Earnings vs. Expenses** trend chart, and a **Quarterly Estimated Tax Set-Aside** planner) and dedicated workspaces for managing **Income**, **Mileage**, **Expenses**, and **Documents**.
- **Color Themes:** Use the **Theme** picker in the top right to switch between 7 built-in themes (*Midnight Slate*, *Clean Dark*, *Emerald Forest*, *Sunset Amber*, *Royal Violet*, *Clean Light*, and *Ocean Breeze*) — your choice is saved automatically.
- **Import Spark Earnings & Auto-Estimated Hours:** Open the **Income** tab, choose an `.xlsx` earnings report exported from the Spark Driver portal, and click **Import Spark .xlsx**. Duplicates are skipped automatically, and daily **Hours Worked** are auto-estimated from your Delivery timestamps (days with only Tips count as `0` hrs) — you can edit any day's hours right in the table (with individual **Save** or header **Save All** buttons), and Overview automatically tracks your Gross and Net Hourly Rate.
- **Log Manual Income:** Add cash tips or other earnings anytime on the **Income** tab.
- **Log Weekly Mileage (Sundays):** Open the **Mileage** tab, enter your end-of-week odometer reading (Start Odometer auto-fills after your first week!) or toggle to **Weekly Miles**, choose your commute percentage in 5% increments (defaults to 15%), and save. Estimated IRS standard mileage deductions are tracked separately from Net Profit so you can compare standard mileage vs. actual vehicle expenses at tax time.
- **Log Expenses, Business-Use % & Edit Anytime:** Open the **Expenses** tab to log expenses (including optional **Business Use %** for shared personal/work bills like phone plans), click **Edit** on any logged expense to fix details without losing its receipt, or attach a receipt photo/PDF and click **Scan Receipt to Autofill** (with one-click **Link Receipt** matching for already-logged expenses). For large backlogs, use **Bulk Receipt Import & Review Queue** to upload dozens of receipts at once: exact matches (same date, amount, and merchant/category) auto-link automatically, while close matches and new expenses wait in a checkbox **Needs Review** table with **Approve Selected** and **Approve All Ready** buttons. You can switch between **Gemini AI** and **Local OCR** anytime and toggle whether Gemini falls back to Local OCR if an API error or daily quota limit occurs.
- **Documents Tab (Tax Forms & Bank Statements):** Keep **1099-NEC**, **1099-K**, **W-2** (great for part-time drivers with a regular day job), prior-year returns, and monthly **Bank & Card Statements** together in one place with click-to-view support — automatically included in **Accountant Packet (`.zip`)**, **Backup All Data (`.zip`)**, and **Restore Backup (`.zip`)** (and excluded from Git).
- **Schedule C Workbook (`.xlsx`) & Accountant Tax Packet (`.zip`):** Click **Schedule C Workbook (.xlsx)** (from **Overview** or the `☰` menu) for an 8-sheet Schedule C–ready workbook (*Schedule C Summary* with Standard Mileage vs. Actual Expenses comparison, Qualified Tips & Part IV odometer info, *Monthly P&L*, *Income Summary*, *All Expenses* with Business % & deductible amounts, *Expense Summary*, *Weekly Mileage*, *Tax Documents*, and *Bank Statements*), or click **Accountant Packet (.zip)** to bundle the Excel workbook + neatly renamed `tax_documents/` & `receipts/` + `statements/` + an accountant cover sheet into one ready-to-send archive.
- **Optional Password Lock & Phone Access (PWA):** Click **`☰` → Password Lock** to protect your dashboard, receipts, statements, and tax forms behind a password or PIN (stored locally as a salted hash in `data/settings.json`). Includes a Web App Manifest so you can install it to your Android/iOS home screen (for example over a private [Tailscale](https://tailscale.com) `tailscale serve --bg 5050` HTTPS link).
- **Backup, Restore & New Year Reset:** Click the `☰` menu in the top right to download a full `.zip` backup, **restore** a previous `.zip` backup (your current data is automatically backed up first), configure **Receipt Scanner** or **Password Lock** settings, or clear data for a new tax year.

---

## Optional: Upgrade Receipt Scanning with a Free Gemini API Key

Receipt scanning works **right out of the box for free and offline** using Local OCR — no account or API key required!

If you want even higher accuracy on faded, crumpled, or rotated receipts (plus **PDF receipt scanning**), you can optionally connect a free Google Gemini API key:

1. Go to https://aistudio.google.com/apikey and sign in with your Google account.
2. Click **Create API key** (choose or create a Google Cloud project if prompted).
3. Copy your new key (it starts with `AIza...`).
4. Open the **Be My Own Boss** dashboard in your browser, click **`☰` → Receipt Scanner**, paste your key, and click **Save API Key**.

> **Security & Privacy:** Your API key is stored only on your own computer inside `data/settings.json` (which is ignored by Git and automatically excluded from `.zip` backups). You can remove it anytime from the same menu to switch back to offline Local OCR. *(Advanced users can also set a `GEMINI_API_KEY` environment variable instead.)*

### Bulk Receipt Import & Overnight Scanning Tips
- **How it works:** In **Expenses → Bulk Receipt Import & Review Queue**, select multiple photos (`.jpg`, `.png`, `.heic`/`.heif` from iPhone) or `.pdf` receipts at once, choose **Gemini AI** or **Local OCR**, pick your **Gemini Vision Model** (defaults to `Gemini 3.5 Flash-Lite` for the highest free-tier quota — 15 RPM / 500 requests/day — with `Gemini 3.1 Flash-Lite`, `Gemini 4 Hydrogen`, `Gemini Helium`, and Flash options also available), pick your Gemini pacing (`6s` free-tier safe default or `12s` gentle overnight), and toggle whether Gemini should **fallback to Local OCR** if it hits an error or daily quota limit (turning fallback *off* pauses the queue cleanly on daily quota limits so you can switch models or click **Resume** later without re-scanning finished items).
- **Multi-Page PDF Splitting & Replacing Existing Receipts:** Use your iPhone **Files** app (**Scan Documents**) or a desktop scanner to scan a whole stack of paper receipts into one multi-page `.pdf` — **Split multi-page PDFs (1 page = 1 receipt)** is enabled by default and automatically breaks it into separate single-page receipts before scanning. You can also replace an existing receipt photo with a cleaner scan either in bulk (check **Allow replacing existing receipts on match**) or one at a time via the **Replace** button in the Logged Expenses table.
- **Exact matches, Re-scan & Duplicate Skip:** Receipts that uniquely match an existing unattached expense on the exact date, exact amount, and merchant/category are **auto-linked** automatically. Everything else (close date matches or new expenses) appears in the **Needs Review** table where you can preview each receipt, adjust fields, click **Re-scan OCR with Gemini** or **Re-scan Selected** to re-run queued photos without re-selecting them, or check rows and click **Approve Selected** / **Approve All Ready**. Re-uploading a folder automatically skips already-scanned or already-matched receipts (toggleable) so you never burn API tokens twice.
- **Important Caveat for Mac / iPhone / iCloud Users:**
  - If your receipt photos live in **iCloud Photos** or **iCloud Drive**, make sure full copies are downloaded to your computer first (in Mac **Photos → Settings → iCloud**, choose **Download Originals to this Mac**, or turn off *Optimize Mac Storage* for iCloud Drive). Cloud-only placeholder files that haven't downloaded yet cannot be read by the browser and will be skipped during bulk upload.
  - On macOS, selecting dozens of photos directly from Chrome's **Photos** sidebar can sometimes trigger browser file-access errors (`ERR_ACCESS_DENIED`). For large batches, export your receipts from the Photos app into a regular folder first (**Photos → Select receipts → `Shift + Cmd + E`**) and select them from that folder instead. Native iPhone `.HEIC` files work directly and are automatically converted to `.jpg` when saved so they open cleanly in every browser.

---

## How to Update Without Losing Your Data

All of your saved numbers and receipts live inside `data/`, `receipts/`, and `backups/` — and **none of those folders are included in GitHub downloads**, so updating is quick and safe:

1. *(Recommended safety habit)* Open the dashboard, click **`☰` → Backup All Data (.zip)**, then close the dashboard window.
2. Download the latest ZIP from GitHub (**Releases → Source code (zip)** or **`<> Code` → Download ZIP**) and unzip it.
3. Open the newly unzipped folder, select everything inside (`Ctrl+A` on Windows / `Cmd+A` on Mac), copy it, and paste it into your existing `BeMyOwnBoss` folder — choosing **Replace** when asked. Your `data/`, `receipts/`, and `backups/` folders stay untouched.
4. Start the dashboard as usual (`launch_dashboard.bat` or `launch_dashboard.sh`).

> **Moving to a new computer or fresh folder?** Just download and start the new copy, click **`☰` → Restore Backup (.zip)**, and pick your backup `.zip` file!

---

## Features Overview
- **Tabbed Dashboard & Themes**: Clean **Overview** summary plus dedicated **Income**, **Mileage**, and **Expenses** tabs, with 7 dark and light color schemes.
- **Spark Earnings Import**: Automatic header detection, category normalization (`Delivery`, `Tips`, `Incentives`, `Other`), and SHA-1 deduplication across uploads.
- **Expenses & Bulk Receipt Scanner**: Track business expenses with optional custom categories, local receipt storage, single & bulk overnight receipt scanning (free offline Local OCR + optional Gemini AI vision upgrade with toggleable OCR fallback), native iPhone `.HEIC`/`.HEIF` support, automatic exact-match receipt linking, and a checkbox review queue.
- **Weekly Mileage Tracking**: Odometer or direct whole-mile entry, selectable commute percentage (`0%`–`100%` in `5%` increments), stacked Business vs. Commute trend chart, and date-aware IRS standard business mileage rates.
- **Tax Export, Backup & Restore**: Multi-sheet Excel export, `.zip` backups, and one-click `.zip` restore with automatic pre-restore safety backups.

## Optional Configuration (Advanced)
Settings live in `src/config.py` and support optional environment variables:
- `HOST` (default: `127.0.0.1`)
- `PORT` (default: `5050`)
- `RECEIPTS_DIR` (default: `<project>/receipts`)
- `GEMINI_API_KEY` (optional — enables Gemini AI receipt scanning instead of Local OCR)

> **Privacy note:** `data/`, `receipts/`, `statements/`, `tax_documents/`, and `backups/` are excluded in `.gitignore` so personal financial records stay local and are never committed to Git.

> **Disclaimer:** This is a personal project provided as-is under the MIT License. Use at your own risk and always verify tax figures with a qualified tax professional.

## Credits
Built with assistance from Google Gemini (Antigravity).
