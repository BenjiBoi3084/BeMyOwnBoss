from __future__ import annotations

import glob
import hashlib
import io
import os
import re
import zipfile
from datetime import datetime
import pandas as pd

from src.config import (
    BACKUPS_DIR,
    DATA_DIR,
    EXPENSES_CSV,
    IMPORTED_INCOME_CSV,
    INCOME_CSV,
    IRS_MILEAGE_RATE,
    IRS_MILEAGE_RATES,
    MILEAGE_CSV,
    RECEIPTS_DIR,
    UPLOADED_EARNINGS_FILE,
)

EXPENSE_COLUMNS = ["date", "category", "description", "amount", "receipt_filename"]
INCOME_COLUMNS = ["date", "category", "description", "amount"]
IMPORTED_COLUMNS = ["row_key", "date", "category", "description", "trip_id", "amount", "source_file"]
MILEAGE_COLUMNS = [
    "week_ending",
    "odometer_start",
    "odometer_end",
    "total_miles",
    "commute_pct",
    "commute_miles",
    "business_miles",
    "notes",
]


def _ensure_dirs() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(RECEIPTS_DIR, exist_ok=True)


def _safe_filename(filename: str) -> str:
    base = os.path.basename(filename)
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{stamp}_{cleaned}"


def _categorize_spark_row(raw_type: str, description: str) -> str:
    """Normalize Spark transaction types into consistent categories.

    Groups both incentives and incentive multipliers under 'Incentives'.
    """
    text = f"{raw_type} {description}".lower()
    if "incentive" in text or "multiplier" in text or "bonus" in text or "quest" in text:
        return "Incentives"
    if "tip" in text:
        return "Tips"
    if any(k in text for k in ("delivery", "trip", "base", "shop", "curbside", "earnings", "order")):
        return "Delivery"
    return "Other"


def _pick_column(df: pd.DataFrame, candidates: list[str]) -> str | None:
    lower_map = {str(c).strip().lower(): c for c in df.columns}
    for cand in candidates:
        if cand in lower_map:
            return lower_map[cand]
    for cand in candidates:
        for low, orig in lower_map.items():
            if cand in low:
                return orig
    return None


def _normalize_date(val) -> str:
    if pd.isna(val):
        return ""
    parsed = pd.to_datetime(val, errors="coerce")
    if pd.notna(parsed):
        return parsed.strftime("%Y-%m-%d")
    return str(val).strip()


def _make_row_key(date_str: str, trip_id: str, category: str, description: str, amount: float) -> str:
    payload = f"{date_str}|{trip_id}|{category}|{description}|{amount:.2f}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def load_expenses() -> pd.DataFrame:
    _ensure_dirs()
    if os.path.exists(EXPENSES_CSV):
        df = pd.read_csv(EXPENSES_CSV)
        for col in EXPENSE_COLUMNS:
            if col not in df.columns:
                df[col] = ""
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
        df["receipt_filename"] = df["receipt_filename"].fillna("").astype(str)
        return df[EXPENSE_COLUMNS]
    return pd.DataFrame(columns=EXPENSE_COLUMNS)


def add_expense(
    category: str,
    description: str,
    amount: float,
    date_str: str | None = None,
    receipt_filename: str = "",
) -> None:
    _ensure_dirs()
    df = load_expenses()
    new_row = {
        "date": date_str or datetime.now().strftime("%Y-%m-%d"),
        "category": category.strip(),
        "description": description.strip(),
        "amount": round(float(amount), 2),
        "receipt_filename": receipt_filename or "",
    }
    df = pd.concat([df, pd.DataFrame([new_row])], ignore_index=True)
    df.to_csv(EXPENSES_CSV, index=False)


def delete_expense(row_index: int) -> bool:
    df = load_expenses()
    if 0 <= row_index < len(df):
        df = df.drop(index=row_index).reset_index(drop=True)
        df.to_csv(EXPENSES_CSV, index=False)
        return True
    return False


def load_manual_income() -> pd.DataFrame:
    _ensure_dirs()
    if os.path.exists(INCOME_CSV):
        df = pd.read_csv(INCOME_CSV)
        for col in INCOME_COLUMNS:
            if col not in df.columns:
                df[col] = ""
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
        return df[INCOME_COLUMNS]
    return pd.DataFrame(columns=INCOME_COLUMNS)


def add_income(
    category: str,
    description: str,
    amount: float,
    date_str: str | None = None,
) -> None:
    _ensure_dirs()
    df = load_manual_income()
    new_row = {
        "date": date_str or datetime.now().strftime("%Y-%m-%d"),
        "category": category.strip(),
        "description": description.strip(),
        "amount": round(float(amount), 2),
    }
    df = pd.concat([df, pd.DataFrame([new_row])], ignore_index=True)
    df.to_csv(INCOME_CSV, index=False)


def delete_income(row_index: int) -> bool:
    df = load_manual_income()
    if 0 <= row_index < len(df):
        df = df.drop(index=row_index).reset_index(drop=True)
        df.to_csv(INCOME_CSV, index=False)
        return True
    return False


def get_irs_mileage_rate(date_str: str | None = None) -> float:
    """Return the applicable IRS standard business mileage rate for a YYYY-MM-DD date."""
    if not date_str:
        return IRS_MILEAGE_RATE
    normalized = str(date_str).strip()
    for effective_from, rate in IRS_MILEAGE_RATES:
        if normalized >= effective_from:
            return float(rate)
    return float(IRS_MILEAGE_RATES[-1][1])


def calc_mileage_deduction(business_miles: float, rate: float) -> float:
    """Calculate rounded dollar deduction consistently across UI and Excel export."""
    return round(float(business_miles) * float(rate), 2)


def _clean_opt_int(val) -> str:
    if pd.isna(val) or str(val).strip() == "":
        return ""
    try:
        return str(int(round(float(val))))
    except (ValueError, TypeError):
        return ""


def load_mileage() -> pd.DataFrame:
    _ensure_dirs()
    if os.path.exists(MILEAGE_CSV):
        df = pd.read_csv(MILEAGE_CSV)
        for col in MILEAGE_COLUMNS:
            if col not in df.columns:
                df[col] = ""
        df["week_ending"] = df["week_ending"].fillna("").astype(str)
        df["odometer_start"] = df["odometer_start"].apply(_clean_opt_int)
        df["odometer_end"] = df["odometer_end"].apply(_clean_opt_int)
        df["total_miles"] = pd.to_numeric(df["total_miles"], errors="coerce").fillna(0).round().astype(int)
        df["commute_pct"] = pd.to_numeric(df["commute_pct"], errors="coerce").fillna(0).round().astype(int)
        df["commute_miles"] = (df["total_miles"] * (df["commute_pct"] / 100.0)).round(2)
        df["business_miles"] = (df["total_miles"] - df["commute_miles"]).round(2)
        df["notes"] = df["notes"].fillna("").astype(str)
        return df[MILEAGE_COLUMNS]
    return pd.DataFrame(columns=MILEAGE_COLUMNS)


def get_latest_odometer(df: pd.DataFrame | None = None) -> int | None:
    """Return the most recent ending odometer reading (int) or None if unavailable."""
    mileage_df = load_mileage() if df is None else df
    if mileage_df.empty or "odometer_end" not in mileage_df.columns:
        return None
    valid = mileage_df[mileage_df["odometer_end"].astype(str).str.fullmatch(r"\d+")].copy()
    if valid.empty:
        return None
    valid["_idx"] = valid.index
    valid = valid.sort_values(["week_ending", "_idx"], ascending=[False, False])
    return int(valid.iloc[0]["odometer_end"])


def add_mileage(
    week_ending: str,
    total_miles: int,
    commute_pct: int,
    notes: str = "",
    odometer_start: int | None = None,
    odometer_end: int | None = None,
) -> dict:
    _ensure_dirs()
    miles_int = int(total_miles)
    pct_int = int(commute_pct)
    commute_miles = round(miles_int * (pct_int / 100.0), 2)
    business_miles = round(miles_int - commute_miles, 2)

    df = load_mileage()
    new_row = {
        "week_ending": week_ending.strip(),
        "odometer_start": str(int(odometer_start)) if odometer_start is not None else "",
        "odometer_end": str(int(odometer_end)) if odometer_end is not None else "",
        "total_miles": miles_int,
        "commute_pct": pct_int,
        "commute_miles": commute_miles,
        "business_miles": business_miles,
        "notes": notes.strip(),
    }
    if df.empty:
        df = pd.DataFrame([new_row], columns=MILEAGE_COLUMNS)
    else:
        df = pd.concat([df, pd.DataFrame([new_row])], ignore_index=True)
    df.to_csv(MILEAGE_CSV, index=False)
    return new_row


def delete_mileage(row_index: int) -> bool:
    df = load_mileage()
    if 0 <= row_index < len(df):
        df = df.drop(index=row_index).reset_index(drop=True)
        df.to_csv(MILEAGE_CSV, index=False)
        return True
    return False


def save_receipt_file(file_storage) -> str:
    if not file_storage or not file_storage.filename:
        return ""
    _ensure_dirs()
    filename = _safe_filename(file_storage.filename)
    file_storage.save(os.path.join(RECEIPTS_DIR, filename))
    return filename


def _parse_spark_excel(path: str, source_name: str | None = None) -> pd.DataFrame:
    source_label = source_name or os.path.basename(path)
    preview = pd.read_excel(path, sheet_name="Transactions", header=None, nrows=25)
    header_row_index = None
    for i, row in preview.iterrows():
        if any(str(val).strip() == "Trip ID" for val in row.values):
            header_row_index = i
            break

    if header_row_index is not None:
        df = pd.read_excel(path, sheet_name="Transactions", header=header_row_index)
    else:
        df = pd.read_excel(path, sheet_name="Transactions", header=5)

    df.columns = [
        str(col).strip() if pd.notna(col) else f"Unnamed_{i}"
        for i, col in enumerate(df.columns)
    ]

    amount_col = _pick_column(df, ["deposited", "amount", "total", "earnings", "net"])
    if not amount_col:
        return pd.DataFrame(columns=IMPORTED_COLUMNS)

    date_col = _pick_column(df, ["transaction date", "date", "posted", "timestamp", "time"])
    type_col = _pick_column(df, ["transaction type", "type", "category", "payment type"])
    desc_col = _pick_column(df, ["description", "details", "memo", "note"])
    trip_col = _pick_column(df, ["trip id", "trip", "order id"])

    df[amount_col] = pd.to_numeric(df[amount_col], errors="coerce")
    df = df.dropna(subset=[amount_col]).reset_index(drop=True)

    rows = []
    for _, row in df.iterrows():
        amount = round(float(row[amount_col]), 2)
        date_str = _normalize_date(row[date_col]) if date_col else ""
        raw_type = "" if not type_col or pd.isna(row[type_col]) else str(row[type_col]).strip()
        raw_desc = "" if not desc_col or pd.isna(row[desc_col]) else str(row[desc_col]).strip()
        trip_id = "" if not trip_col or pd.isna(row[trip_col]) else str(row[trip_col]).strip()

        category = _categorize_spark_row(raw_type, raw_desc)
        description = raw_desc or raw_type or ("Spark Trip" if trip_id else "Spark Deposit")
        row_key = _make_row_key(date_str, trip_id, category, description, amount)

        rows.append(
            {
                "row_key": row_key,
                "date": date_str,
                "category": category,
                "description": description,
                "trip_id": trip_id,
                "amount": amount,
                "source_file": source_label,
            }
        )

    return pd.DataFrame(rows, columns=IMPORTED_COLUMNS)


def load_imported_income() -> tuple[pd.DataFrame, str | None]:
    _ensure_dirs()
    if os.path.exists(IMPORTED_INCOME_CSV):
        df = pd.read_csv(IMPORTED_INCOME_CSV)
        for col in IMPORTED_COLUMNS:
            if col not in df.columns:
                df[col] = ""
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
        for col in ("row_key", "date", "category", "description", "trip_id", "source_file"):
            df[col] = df[col].fillna("").astype(str)
        sources = [s for s in df["source_file"].unique().tolist() if s]
        label = f"{len(sources)} import file(s)" if len(sources) > 1 else (sources[0] if sources else None)
        return df[IMPORTED_COLUMNS], label

    # One-time auto-seed from existing spark_earnings.xlsx or Downloads export
    seed_path = find_latest_earnings_file()
    if not seed_path:
        return pd.DataFrame(columns=IMPORTED_COLUMNS), None
    try:
        seeded = _parse_spark_excel(seed_path, source_name=os.path.basename(seed_path))
        if not seeded.empty:
            seeded = seeded.drop_duplicates(subset=["row_key"]).reset_index(drop=True)
            seeded.to_csv(IMPORTED_INCOME_CSV, index=False)
        return seeded, os.path.basename(seed_path)
    except Exception:
        return pd.DataFrame(columns=IMPORTED_COLUMNS), None


def import_spark_excel(file_storage) -> tuple[int, int]:
    """Save uploaded Spark .xlsx, merge into imported_income.csv without duplicates.

    Returns (added_count, duplicate_count).
    """
    _ensure_dirs()
    source_name = os.path.basename(file_storage.filename or "spark_earnings.xlsx")
    file_storage.save(UPLOADED_EARNINGS_FILE)

    new_df = _parse_spark_excel(UPLOADED_EARNINGS_FILE, source_name=source_name)
    if new_df.empty:
        return 0, 0

    existing_df, _ = load_imported_income()
    existing_keys = set(existing_df["row_key"].astype(str).tolist()) if not existing_df.empty else set()

    new_df = new_df.drop_duplicates(subset=["row_key"]).reset_index(drop=True)
    fresh_df = new_df[~new_df["row_key"].isin(existing_keys)].copy()

    added_count = len(fresh_df)
    dup_count = len(new_df) - added_count

    if added_count > 0:
        combined = pd.concat([existing_df, fresh_df], ignore_index=True)
        combined.to_csv(IMPORTED_INCOME_CSV, index=False)

    return added_count, dup_count


def find_latest_earnings_file() -> str | None:
    candidates = []
    if os.path.exists(UPLOADED_EARNINGS_FILE):
        candidates.append(UPLOADED_EARNINGS_FILE)

    downloads_dir = os.path.join(os.path.expanduser("~"), "Downloads")
    if os.path.isdir(downloads_dir):
        candidates.extend(glob.glob(os.path.join(downloads_dir, "earnings_export*.xlsx")))

    if not candidates:
        return None
    return max(candidates, key=os.path.getmtime)


def create_backup_zip(save_copy: bool = True, prefix: str = "BeMyOwnBoss_Backup") -> tuple[io.BytesIO, str]:
    """Create a zip archive containing all CSV logs, Spark Excel export, and receipts."""
    os.makedirs(BACKUPS_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    filename = f"{prefix}_{stamp}.zip"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in (EXPENSES_CSV, INCOME_CSV, IMPORTED_INCOME_CSV, MILEAGE_CSV, UPLOADED_EARNINGS_FILE):
            if os.path.exists(path):
                zf.write(path, arcname=os.path.join("data", os.path.basename(path)))

        if os.path.isdir(RECEIPTS_DIR):
            for entry in os.listdir(RECEIPTS_DIR):
                full_path = os.path.join(RECEIPTS_DIR, entry)
                if os.path.isfile(full_path):
                    zf.write(full_path, arcname=os.path.join("receipts", entry))

    buf.seek(0)
    if save_copy:
        backup_path = os.path.join(BACKUPS_DIR, filename)
        with open(backup_path, "wb") as f:
            f.write(buf.getvalue())
        buf.seek(0)

    return buf, filename


def clear_all_data(clear_receipts: bool = False) -> str:
    """Save a safety backup first, then reset all data files for a fresh year."""
    _, backup_name = create_backup_zip(save_copy=True, prefix="BeMyOwnBoss_PreClear_SafetyBackup")

    for path in (EXPENSES_CSV, INCOME_CSV, IMPORTED_INCOME_CSV, MILEAGE_CSV, UPLOADED_EARNINGS_FILE):
        if os.path.exists(path):
            os.remove(path)

    if clear_receipts and os.path.isdir(RECEIPTS_DIR):
        for entry in os.listdir(RECEIPTS_DIR):
            full_path = os.path.join(RECEIPTS_DIR, entry)
            if os.path.isfile(full_path):
                os.remove(full_path)

    return backup_name


ALLOWED_BACKUP_DATA_FILES = {
    os.path.basename(EXPENSES_CSV): EXPENSES_CSV,
    os.path.basename(INCOME_CSV): INCOME_CSV,
    os.path.basename(IMPORTED_INCOME_CSV): IMPORTED_INCOME_CSV,
    os.path.basename(MILEAGE_CSV): MILEAGE_CSV,
    os.path.basename(UPLOADED_EARNINGS_FILE): UPLOADED_EARNINGS_FILE,
}


def restore_backup_zip(file_storage) -> tuple[int, int, str]:
    """Safely restore data CSVs, Spark Excel export, and receipts from a backup .zip.

    Automatically saves a pre-restore safety backup first.
    Returns (data_files_restored, receipts_restored, safety_backup_filename).
    """
    _ensure_dirs()
    raw_bytes = file_storage.read()
    buf = io.BytesIO(raw_bytes)

    try:
        zf = zipfile.ZipFile(buf, "r")
    except zipfile.BadZipFile as exc:
        raise ValueError("The uploaded file is not a valid .zip archive.") from exc

    with zf:
        data_members: list[tuple[zipfile.ZipInfo, str]] = []
        receipt_members: list[tuple[zipfile.ZipInfo, str]] = []

        for info in zf.infolist():
            if info.is_dir():
                continue
            norm = info.filename.replace("\\", "/").lstrip("/")
            if not norm or norm.startswith("__MACOSX/"):
                continue
            parts = norm.split("/")
            base = parts[-1]
            if not base or base in (".", "..", ".DS_Store", "Thumbs.db"):
                continue

            if len(parts) == 2 and parts[0].lower() == "data" and base in ALLOWED_BACKUP_DATA_FILES:
                data_members.append((info, ALLOWED_BACKUP_DATA_FILES[base]))
            elif len(parts) == 2 and parts[0].lower() == "receipts":
                safe_base = os.path.basename(base)
                if safe_base and safe_base not in (".", ".."):
                    receipt_members.append((info, os.path.join(RECEIPTS_DIR, safe_base)))

        if not data_members and not receipt_members:
            raise ValueError(
                "No Be My Own Boss data or receipt files were found inside that .zip backup."
            )

        _, safety_backup = create_backup_zip(
            save_copy=True, prefix="BeMyOwnBoss_PreRestore_SafetyBackup"
        )

        # Reset current data files before writing backup contents so stale files don't mix in
        if data_members:
            for path in ALLOWED_BACKUP_DATA_FILES.values():
                if os.path.exists(path):
                    os.remove(path)

        for info, dest_path in data_members:
            with zf.open(info, "r") as src, open(dest_path, "wb") as dst:
                dst.write(src.read())

        for info, dest_path in receipt_members:
            with zf.open(info, "r") as src, open(dest_path, "wb") as dst:
                dst.write(src.read())

    return len(data_members), len(receipt_members), safety_backup
