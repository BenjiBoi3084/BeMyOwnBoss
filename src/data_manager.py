from __future__ import annotations

import glob
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import zipfile
from datetime import datetime
import pandas as pd
from werkzeug.security import check_password_hash, generate_password_hash

from src.config import (
    BACKUPS_DIR,
    DAILY_HOURS_CSV,
    DATA_DIR,
    EXPENSES_CSV,
    GEMINI_MODEL,
    GEMINI_VISION_MODEL_IDS,
    IMPORTED_INCOME_CSV,
    INCOME_CSV,
    IRS_MILEAGE_RATE,
    IRS_MILEAGE_RATES,
    MILEAGE_CSV,
    RECEIPTS_DIR,
    SETTINGS_FILE,
    STATEMENTS_CSV,
    STATEMENTS_DIR,
    TAX_DOCS_CSV,
    TAX_DOCS_DIR,
    UPLOADED_EARNINGS_FILE,
)

EXPENSE_COLUMNS = ["date", "category", "description", "amount", "business_pct", "receipt_filename"]
INCOME_COLUMNS = ["date", "category", "description", "amount"]
IMPORTED_COLUMNS = ["row_key", "date", "category", "description", "trip_id", "amount", "source_file"]
DAILY_HOURS_COLUMNS = ["date", "hours", "source"]
STATEMENT_COLUMNS = ["statement_period", "account_name", "notes", "original_filename", "filename", "uploaded_at"]
TAX_DOC_COLUMNS = ["tax_year", "doc_type", "issuer", "notes", "original_filename", "filename", "uploaded_at"]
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
    os.makedirs(STATEMENTS_DIR, exist_ok=True)
    os.makedirs(TAX_DOCS_DIR, exist_ok=True)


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


def _make_row_key(
    timestamp_or_date: str,
    trip_id: str,
    category: str,
    description: str,
    amount: float,
    occurrence: int = 1,
) -> str:
    payload = f"{timestamp_or_date}|{trip_id}|{category}|{description}|{amount:.2f}"
    if occurrence > 1:
        payload = f"{payload}|#{occurrence}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def _clean_business_pct(val) -> int:
    if pd.isna(val) or str(val).strip() == "":
        return 100
    try:
        pct = int(round(float(val)))
        return max(1, min(100, pct))
    except (ValueError, TypeError):
        return 100


def calc_deductible_amount(amount: float, business_pct: int = 100) -> float:
    """Return rounded business-deductible dollar amount for an expense."""
    pct = max(1, min(100, int(business_pct)))
    return round(float(amount) * (pct / 100.0), 2)


def load_expenses() -> pd.DataFrame:
    _ensure_dirs()
    if os.path.exists(EXPENSES_CSV):
        df = pd.read_csv(EXPENSES_CSV)
        for col in EXPENSE_COLUMNS:
            if col not in df.columns:
                df[col] = 100 if col == "business_pct" else ""
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
        df["business_pct"] = df["business_pct"].apply(_clean_business_pct)
        df["receipt_filename"] = df["receipt_filename"].astype(object).fillna("").astype(str)
        return df[EXPENSE_COLUMNS]
    return pd.DataFrame(columns=EXPENSE_COLUMNS)


def add_expense(
    category: str,
    description: str,
    amount: float,
    date_str: str | None = None,
    receipt_filename: str = "",
    business_pct: int = 100,
) -> None:
    _ensure_dirs()
    df = load_expenses()
    new_row = {
        "date": date_str or datetime.now().strftime("%Y-%m-%d"),
        "category": category.strip(),
        "description": description.strip(),
        "amount": round(float(amount), 2),
        "business_pct": _clean_business_pct(business_pct),
        "receipt_filename": receipt_filename or "",
    }
    df = pd.concat([df, pd.DataFrame([new_row])], ignore_index=True)
    df.to_csv(EXPENSES_CSV, index=False)


def update_expense(
    row_index: int,
    category: str,
    description: str,
    amount: float,
    date_str: str,
    business_pct: int = 100,
) -> dict | None:
    """Update an existing logged expense while preserving its attached receipt."""
    df = load_expenses()
    if 0 <= row_index < len(df):
        df.at[row_index, "date"] = date_str.strip()
        df.at[row_index, "category"] = category.strip()
        df.at[row_index, "description"] = description.strip()
        df.at[row_index, "amount"] = round(float(amount), 2)
        df.at[row_index, "business_pct"] = _clean_business_pct(business_pct)
        df.to_csv(EXPENSES_CSV, index=False)
        row = df.iloc[row_index]
        return {
            "id": int(row_index),
            "date": str(row["date"]),
            "category": str(row["category"]),
            "description": str(row["description"]),
            "amount": float(row["amount"]),
            "business_pct": int(row["business_pct"]),
            "receipt_filename": str(row["receipt_filename"]),
        }
    return None


def delete_expense(row_index: int) -> bool:
    df = load_expenses()
    if 0 <= row_index < len(df):
        df = df.drop(index=row_index).reset_index(drop=True)
        df.to_csv(EXPENSES_CSV, index=False)
        return True
    return False


def attach_receipt_to_expense(row_index: int, receipt_filename: str, remove_old_file: bool = False) -> dict | None:
    """Attach (or replace) a saved receipt filename on an existing logged expense row."""
    df = load_expenses()
    if 0 <= row_index < len(df):
        old_filename = str(df.at[row_index, "receipt_filename"]).strip()
        df.at[row_index, "receipt_filename"] = receipt_filename
        df.to_csv(EXPENSES_CSV, index=False)

        if remove_old_file and old_filename and old_filename != receipt_filename:
            still_used = (df["receipt_filename"].astype(str).str.strip() == old_filename).any()
            if not still_used:
                old_path = os.path.join(RECEIPTS_DIR, os.path.basename(old_filename))
                if os.path.isfile(old_path):
                    try:
                        os.remove(old_path)
                    except OSError:
                        pass

        row = df.iloc[row_index]
        return {
            "id": int(row_index),
            "date": str(row["date"]),
            "category": str(row["category"]),
            "description": str(row["description"]),
            "amount": float(row["amount"]),
            "receipt_filename": str(row["receipt_filename"]),
            "replaced_receipt": old_filename if (old_filename and old_filename != receipt_filename) else "",
        }
    return None


MERCHANT_ALIAS_GROUPS = (
    {"murphy", "walmart"},
    {"bucee", "bucees", "buc"},
    {"love", "loves"},
    {"oreilly", "reilly"},
    {"att", "at"},
)


def _expand_merchant_tokens(tokens: set[str]) -> set[str]:
    expanded = set(tokens)
    for group in MERCHANT_ALIAS_GROUPS:
        if expanded & group:
            expanded.update(group)
    return expanded


def find_matching_unattached_expenses(
    amount: float | None,
    date_str: str = "",
    description: str = "",
    category: str = "",
    max_day_diff: int = 7,
    include_attached: bool = False,
) -> list[dict]:
    """Find logged expenses that closely match a scanned receipt.

    By default only returns expenses with no receipt saved. Set include_attached=True
    to also match expenses that already have a receipt (e.g., to replace a photo with a scan).
    """
    if amount is None or amount <= 0:
        return []

    df = load_expenses()
    if df.empty:
        return []

    scan_dt = None
    swapped_scan_dt = None
    if date_str:
        try:
            scan_dt = datetime.strptime(date_str.strip(), "%Y-%m-%d").date()
            if scan_dt.day <= 12 and scan_dt.month != scan_dt.day:
                swapped_scan_dt = datetime(scan_dt.year, scan_dt.day, scan_dt.month).date()
        except ValueError:
            scan_dt = None

    scan_tokens = _expand_merchant_tokens(
        {tok for tok in re.findall(r"[a-z0-9]+", (description or "").lower()) if len(tok) >= 2}
    )
    scan_cat = (category or "").strip().lower()

    candidates: list[tuple[int, str, dict]] = []
    for idx, row in df.iterrows():
        existing_receipt = str(row["receipt_filename"]).strip()
        if existing_receipt and not include_attached:
            continue
        row_amt = round(float(row["amount"]), 2)
        if abs(row_amt - round(float(amount), 2)) > 0.01:
            continue

        row_date_str = str(row["date"]).strip()
        day_diff = None
        date_swapped = False
        score = 0

        if scan_dt and row_date_str:
            try:
                row_dt = datetime.strptime(row_date_str, "%Y-%m-%d").date()
                day_diff = abs((row_dt - scan_dt).days)
                if day_diff > max_day_diff and swapped_scan_dt is not None:
                    swap_diff = abs((row_dt - swapped_scan_dt).days)
                    if swap_diff <= 1:
                        # Likely MM/DD vs DD/MM swap — surface for review (not exact auto-link)
                        day_diff = swap_diff + 100
                        date_swapped = True
            except ValueError:
                day_diff = None

        if day_diff is not None:
            if not date_swapped and day_diff > max_day_diff:
                continue
            if date_swapped:
                score += 65
            elif day_diff == 0:
                score += 100
            elif day_diff <= 1:
                score += 85
            elif day_diff <= 3:
                score += 70
            else:
                score += 50

        row_cat = str(row["category"]).strip().lower()
        row_desc = str(row["description"]).strip()
        row_tokens = _expand_merchant_tokens(
            {tok for tok in re.findall(r"[a-z0-9]+", row_desc.lower()) if len(tok) >= 2}
        )

        cat_match = bool(scan_cat and row_cat == scan_cat)
        token_overlap = bool(scan_tokens and row_tokens and (
            scan_tokens & row_tokens
            or any(a in b or b in a for a in scan_tokens for b in row_tokens if min(len(a), len(b)) >= 3)
        ))

        if cat_match:
            score += 20
        if token_overlap:
            score += 25
        # Prefer unattached expenses slightly over already-attached ones on tie
        if not existing_receipt:
            score += 5

        # If we had no usable date, require at least category or merchant similarity
        if day_diff is None and not (cat_match or token_overlap):
            continue

        candidates.append(
            (
                score,
                row_date_str,
                {
                    "id": int(idx),
                    "date": row_date_str,
                    "category": str(row["category"]).strip(),
                    "description": row_desc,
                    "amount": row_amt,
                    "day_diff": None if date_swapped else day_diff,
                    "date_swapped": date_swapped,
                    "cat_match": cat_match,
                    "token_overlap": token_overlap,
                    "has_receipt": bool(existing_receipt),
                    "existing_receipt": existing_receipt,
                },
            )
        )

    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in candidates[:3]]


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
        df["week_ending"] = df["week_ending"].astype(object).fillna("").astype(str)
        df["odometer_start"] = df["odometer_start"].apply(_clean_opt_int)
        df["odometer_end"] = df["odometer_end"].apply(_clean_opt_int)
        df["total_miles"] = pd.to_numeric(df["total_miles"], errors="coerce").fillna(0).round().astype(int)
        df["commute_pct"] = pd.to_numeric(df["commute_pct"], errors="coerce").fillna(0).round().astype(int)
        df["commute_miles"] = (df["total_miles"] * (df["commute_pct"] / 100.0)).round(2)
        df["business_miles"] = (df["total_miles"] - df["commute_miles"]).round(2)
        df["notes"] = df["notes"].astype(object).fillna("").astype(str)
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


def update_mileage_commute(row_index: int, commute_pct: int) -> dict | None:
    """Update the commute percentage on a single logged mileage week and recalculate miles."""
    df = load_mileage()
    if 0 <= row_index < len(df):
        pct_int = int(commute_pct)
        total_miles = int(df.at[row_index, "total_miles"])
        commute_miles = round(total_miles * (pct_int / 100.0), 2)
        business_miles = round(total_miles - commute_miles, 2)
        df.at[row_index, "commute_pct"] = pct_int
        df.at[row_index, "commute_miles"] = commute_miles
        df.at[row_index, "business_miles"] = business_miles
        df.to_csv(MILEAGE_CSV, index=False)
        return {
            "id": int(row_index),
            "week_ending": str(df.at[row_index, "week_ending"]),
            "total_miles": total_miles,
            "commute_pct": pct_int,
            "commute_miles": commute_miles,
            "business_miles": business_miles,
        }
    return None


def bulk_update_mileage_commute(updates: dict[int, int]) -> int:
    """Update commute percentages for multiple mileage rows in a single write."""
    if not updates:
        return 0
    df = load_mileage()
    if df.empty:
        return 0
    count = 0
    for row_index, commute_pct in updates.items():
        if 0 <= row_index < len(df):
            pct_int = int(commute_pct)
            total_miles = int(df.at[row_index, "total_miles"])
            commute_miles = round(total_miles * (pct_int / 100.0), 2)
            business_miles = round(total_miles - commute_miles, 2)
            df.at[row_index, "commute_pct"] = pct_int
            df.at[row_index, "commute_miles"] = commute_miles
            df.at[row_index, "business_miles"] = business_miles
            count += 1
    if count > 0:
        df.to_csv(MILEAGE_CSV, index=False)
    return count


def load_settings() -> dict:
    _ensure_dirs()
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except (OSError, ValueError):
            pass
    return {}


def save_settings(updates: dict) -> dict:
    _ensure_dirs()
    data = load_settings()
    data.update(updates)
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    return data


def get_gemini_api_key() -> tuple[str, str]:
    """Return (api_key, source) where source is 'env', 'saved', or ''."""
    env_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if env_key:
        return env_key, "env"
    saved_key = str(load_settings().get("gemini_api_key", "")).strip()
    if saved_key:
        return saved_key, "saved"
    return "", ""


def set_gemini_api_key(api_key: str) -> None:
    save_settings({"gemini_api_key": api_key.strip()})


def get_or_create_secret_key() -> str:
    """Return a persistent per-install Flask session secret key stored in data/settings.json."""
    settings = load_settings()
    key = str(settings.get("session_secret_key", "")).strip()
    if len(key) >= 32:
        return key
    key = secrets.token_hex(32)
    try:
        save_settings({"session_secret_key": key})
    except OSError:
        pass
    return key


def is_password_lock_enabled() -> bool:
    """Return True when a dashboard password/PIN hash is configured."""
    return bool(str(load_settings().get("password_hash", "")).strip())


def get_auth_nonce() -> str:
    """Return the current session nonce so changing/disabling password logs out old sessions."""
    return str(load_settings().get("auth_nonce", "")).strip()


def set_dashboard_password(password: str) -> str:
    """Hash and store a new dashboard password/PIN, rotating the session nonce."""
    pw = str(password or "")
    if len(pw) < 4:
        raise ValueError("Password or PIN must be at least 4 characters long.")
    pw_hash = generate_password_hash(pw)
    nonce = secrets.token_hex(16)
    save_settings({"password_hash": pw_hash, "auth_nonce": nonce})
    return nonce


def verify_dashboard_password(password: str) -> bool:
    """Verify a candidate password/PIN against the stored hash."""
    pw_hash = str(load_settings().get("password_hash", "")).strip()
    if not pw_hash:
        return True
    return check_password_hash(pw_hash, str(password or ""))


def disable_dashboard_password() -> None:
    """Remove the stored password hash and rotate the session nonce."""
    save_settings({"password_hash": "", "auth_nonce": secrets.token_hex(16)})


def get_scanner_preferences() -> dict:
    """Return active receipt scanner preferences (engine, model & OCR fallback)."""
    settings = load_settings()
    api_key, key_source = get_gemini_api_key()
    has_key = bool(api_key)

    saved_engine = str(settings.get("scanner_engine", "")).strip().lower()
    if saved_engine not in ("gemini", "local_ocr"):
        engine = "gemini" if has_key else "local_ocr"
    elif saved_engine == "gemini" and not has_key:
        engine = "local_ocr"
    else:
        engine = saved_engine

    fallback_raw = settings.get("fallback_to_ocr", True)
    fallback_to_ocr = bool(fallback_raw)

    saved_model = str(settings.get("gemini_model", "")).strip()
    gemini_model = saved_model if saved_model in GEMINI_VISION_MODEL_IDS else GEMINI_MODEL

    return {
        "engine": engine,
        "fallback_to_ocr": fallback_to_ocr,
        "gemini_model": gemini_model,
        "has_api_key": has_key,
        "key_source": key_source,
    }


def save_scanner_preferences(
    engine: str | None = None,
    fallback_to_ocr: bool | None = None,
    gemini_model: str | None = None,
) -> dict:
    updates = {}
    if engine in ("gemini", "local_ocr"):
        updates["scanner_engine"] = engine
    if fallback_to_ocr is not None:
        updates["fallback_to_ocr"] = bool(fallback_to_ocr)
    if gemini_model and gemini_model in GEMINI_VISION_MODEL_IDS:
        updates["gemini_model"] = gemini_model
    if updates:
        save_settings(updates)
    return get_scanner_preferences()


def _convert_heic_to_jpeg(src_path: str, dest_dir: str, safe_filename: str) -> str:
    """If a receipt is .heic/.heif, convert to browser-viewable JPEG in dest_dir."""
    lower = safe_filename.lower()
    if not (lower.endswith(".heic") or lower.endswith(".heif")):
        return ""
    try:
        from PIL import Image, ImageOps
        from src.receipt_scanner import ensure_heif_registered

        ensure_heif_registered()
        img = Image.open(src_path)
        img = ImageOps.exif_transpose(img).convert("RGB")
        jpg_name = os.path.splitext(safe_filename)[0] + ".jpg"
        img.save(os.path.join(dest_dir, jpg_name), format="JPEG", quality=88, optimize=True)
        return jpg_name
    except Exception:
        return ""


def save_receipt_from_path(src_path: str, original_filename: str) -> str:
    """Copy a staged receipt file into RECEIPTS_DIR with a safe timestamped name.

    Converts iPhone .heic/.heif files to .jpg so View Receipt works in all browsers.
    """
    if not src_path or not os.path.isfile(src_path):
        return ""
    _ensure_dirs()
    filename = _safe_filename(original_filename or os.path.basename(src_path))
    converted = _convert_heic_to_jpeg(src_path, RECEIPTS_DIR, filename)
    if converted:
        return converted
    shutil.copy2(src_path, os.path.join(RECEIPTS_DIR, filename))
    return filename


def save_receipt_file(file_storage) -> str:
    if not file_storage or not file_storage.filename:
        return ""
    _ensure_dirs()
    filename = _safe_filename(file_storage.filename)
    dest_path = os.path.join(RECEIPTS_DIR, filename)
    file_storage.save(dest_path)
    converted = _convert_heic_to_jpeg(dest_path, RECEIPTS_DIR, filename)
    if converted:
        try:
            os.remove(dest_path)
        except OSError:
            pass
        return converted
    return filename


def load_statements() -> pd.DataFrame:
    _ensure_dirs()
    if os.path.exists(STATEMENTS_CSV):
        df = pd.read_csv(STATEMENTS_CSV)
        for col in STATEMENT_COLUMNS:
            if col not in df.columns:
                df[col] = ""
        for col in STATEMENT_COLUMNS:
            df[col] = df[col].astype(object).fillna("").astype(str).str.strip()
        return df[STATEMENT_COLUMNS]
    return pd.DataFrame(columns=STATEMENT_COLUMNS)


def save_statement_file(file_storage) -> tuple[str, str]:
    """Save an uploaded bank/card statement to STATEMENTS_DIR.

    Returns (saved_filename, original_filename).
    """
    if not file_storage or not file_storage.filename:
        return "", ""
    _ensure_dirs()
    orig_name = os.path.basename(file_storage.filename)
    filename = _safe_filename(orig_name)
    dest_path = os.path.join(STATEMENTS_DIR, filename)
    file_storage.save(dest_path)
    converted = _convert_heic_to_jpeg(dest_path, STATEMENTS_DIR, filename)
    if converted:
        try:
            os.remove(dest_path)
        except OSError:
            pass
        return converted, orig_name
    return filename, orig_name


def add_statement(
    filename: str,
    original_filename: str,
    statement_period: str = "",
    account_name: str = "",
    notes: str = "",
) -> None:
    _ensure_dirs()
    df = load_statements()
    new_row = {
        "statement_period": statement_period.strip(),
        "account_name": account_name.strip(),
        "notes": notes.strip(),
        "original_filename": original_filename.strip(),
        "filename": filename.strip(),
        "uploaded_at": datetime.now().strftime("%Y-%m-%d"),
    }
    df = pd.concat([df, pd.DataFrame([new_row])], ignore_index=True)
    df.to_csv(STATEMENTS_CSV, index=False)


def delete_statement(row_index: int) -> bool:
    df = load_statements()
    if 0 <= row_index < len(df):
        target_file = str(df.at[row_index, "filename"]).strip()
        df = df.drop(index=row_index).reset_index(drop=True)
        df.to_csv(STATEMENTS_CSV, index=False)
        if target_file:
            still_used = (df["filename"].astype(str).str.strip() == target_file).any()
            if not still_used:
                full_path = os.path.join(STATEMENTS_DIR, os.path.basename(target_file))
                if os.path.isfile(full_path):
                    try:
                        os.remove(full_path)
                    except OSError:
                        pass
        return True
    return False


def load_tax_documents() -> pd.DataFrame:
    _ensure_dirs()
    if os.path.exists(TAX_DOCS_CSV):
        df = pd.read_csv(TAX_DOCS_CSV)
        for col in TAX_DOC_COLUMNS:
            if col not in df.columns:
                df[col] = ""
        for col in TAX_DOC_COLUMNS:
            df[col] = df[col].astype(object).fillna("").astype(str).str.strip()
        return df[TAX_DOC_COLUMNS]
    return pd.DataFrame(columns=TAX_DOC_COLUMNS)


def save_tax_document_file(file_storage) -> tuple[str, str]:
    """Save an uploaded 1099/W-2/tax form to TAX_DOCS_DIR.

    Returns (saved_filename, original_filename).
    """
    if not file_storage or not file_storage.filename:
        return "", ""
    _ensure_dirs()
    orig_name = os.path.basename(file_storage.filename)
    filename = _safe_filename(orig_name)
    dest_path = os.path.join(TAX_DOCS_DIR, filename)
    file_storage.save(dest_path)
    converted = _convert_heic_to_jpeg(dest_path, TAX_DOCS_DIR, filename)
    if converted:
        try:
            os.remove(dest_path)
        except OSError:
            pass
        return converted, orig_name
    return filename, orig_name


def add_tax_document(
    filename: str,
    original_filename: str,
    tax_year: str = "",
    doc_type: str = "1099-NEC",
    issuer: str = "",
    notes: str = "",
) -> None:
    _ensure_dirs()
    df = load_tax_documents()
    new_row = {
        "tax_year": str(tax_year or "").strip(),
        "doc_type": doc_type.strip() or "Other Tax Document",
        "issuer": issuer.strip(),
        "notes": notes.strip(),
        "original_filename": original_filename.strip(),
        "filename": filename.strip(),
        "uploaded_at": datetime.now().strftime("%Y-%m-%d"),
    }
    df = pd.concat([df, pd.DataFrame([new_row])], ignore_index=True)
    df.to_csv(TAX_DOCS_CSV, index=False)


def delete_tax_document(row_index: int) -> bool:
    df = load_tax_documents()
    if 0 <= row_index < len(df):
        target_file = str(df.at[row_index, "filename"]).strip()
        df = df.drop(index=row_index).reset_index(drop=True)
        df.to_csv(TAX_DOCS_CSV, index=False)
        if target_file:
            still_used = (df["filename"].astype(str).str.strip() == target_file).any()
            if not still_used:
                full_path = os.path.join(TAX_DOCS_DIR, os.path.basename(target_file))
                if os.path.isfile(full_path):
                    try:
                        os.remove(full_path)
                    except OSError:
                        pass
        return True
    return False


def _parse_spark_excel_with_hours(
    path: str, source_name: str | None = None
) -> tuple[pd.DataFrame, dict[str, float]]:
    """Parse Spark Transactions sheet and estimate daily hours worked from Delivery timestamps.

    Days with only Tips/Incentives (no Delivery trips) are estimated as 0.0 hours.
    Consecutive Delivery trips separated by > 2.0 hours are split into separate shifts,
    with a 0.5h pickup/drive allowance per shift, rounded to the nearest 0.25 hour.
    """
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
        return pd.DataFrame(columns=IMPORTED_COLUMNS), {}

    date_col = _pick_column(df, ["transaction date", "date", "posted", "timestamp", "time"])
    type_col = _pick_column(df, ["transaction type", "type", "category", "payment type"])
    desc_col = _pick_column(df, ["description", "details", "memo", "note"])
    trip_col = _pick_column(df, ["trip id", "trip", "order id"])

    df[amount_col] = pd.to_numeric(df[amount_col], errors="coerce")
    df = df.dropna(subset=[amount_col]).reset_index(drop=True)

    rows = []
    all_days: set[str] = set()
    delivery_timestamps: dict[str, list[pd.Timestamp]] = {}
    base_sig_counts: dict[tuple, int] = {}

    for _, row in df.iterrows():
        amount = round(float(row[amount_col]), 2)
        raw_date_val = row[date_col] if date_col else None
        parsed_ts = pd.to_datetime(raw_date_val, errors="coerce") if date_col and pd.notna(raw_date_val) else pd.NaT
        date_str = parsed_ts.strftime("%Y-%m-%d") if pd.notna(parsed_ts) else (_normalize_date(raw_date_val) if date_col else "")
        ts_key = parsed_ts.strftime("%Y-%m-%d %H:%M:%S") if pd.notna(parsed_ts) else date_str
        raw_type = "" if not type_col or pd.isna(row[type_col]) else str(row[type_col]).strip()
        raw_desc = "" if not desc_col or pd.isna(row[desc_col]) else str(row[desc_col]).strip()
        trip_id = "" if not trip_col or pd.isna(row[trip_col]) else str(row[trip_col]).strip()

        # Skip footer/note rows that have no date and no earning type
        if not date_str and not raw_type and not raw_desc:
            continue

        category = _categorize_spark_row(raw_type, raw_desc)
        description = raw_desc or raw_type or ("Spark Trip" if trip_id else "Spark Deposit")

        base_sig = (ts_key, trip_id, category, description, f"{amount:.2f}")
        occ = base_sig_counts.get(base_sig, 0) + 1
        base_sig_counts[base_sig] = occ
        row_key = _make_row_key(ts_key, trip_id, category, description, amount, occurrence=occ)

        if date_str:
            all_days.add(date_str)
            if category == "Delivery" and pd.notna(parsed_ts):
                delivery_timestamps.setdefault(date_str, []).append(parsed_ts)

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

    estimated_hours: dict[str, float] = {}
    for day in sorted(all_days):
        ts_list = sorted(set(delivery_timestamps.get(day, [])))
        if not ts_list:
            estimated_hours[day] = 0.0
            continue
        shifts: list[list[pd.Timestamp]] = [[ts_list[0]]]
        for ts in ts_list[1:]:
            gap_hrs = (ts - shifts[-1][-1]).total_seconds() / 3600.0
            if gap_hrs > 2.0:
                shifts.append([ts])
            else:
                shifts[-1].append(ts)
        raw_hours = sum(((s[-1] - s[0]).total_seconds() / 3600.0) + 0.5 for s in shifts)
        estimated_hours[day] = round(raw_hours * 4) / 4  # nearest 0.25 hr

    return pd.DataFrame(rows, columns=IMPORTED_COLUMNS), estimated_hours


def _parse_spark_excel(path: str, source_name: str | None = None) -> pd.DataFrame:
    df, _ = _parse_spark_excel_with_hours(path, source_name=source_name)
    return df


def load_daily_hours() -> pd.DataFrame:
    _ensure_dirs()
    if os.path.exists(DAILY_HOURS_CSV):
        df = pd.read_csv(DAILY_HOURS_CSV)
        for col in DAILY_HOURS_COLUMNS:
            if col not in df.columns:
                df[col] = ""
        df["date"] = df["date"].astype(object).fillna("").astype(str).str.strip()
        df["hours"] = pd.to_numeric(df["hours"], errors="coerce").fillna(0.0).round(2)
        df["source"] = df["source"].astype(object).fillna("manual").astype(str).str.strip()
        df = df[df["date"] != ""].drop_duplicates(subset=["date"], keep="last").reset_index(drop=True)
        return df[DAILY_HOURS_COLUMNS]
    return pd.DataFrame(columns=DAILY_HOURS_COLUMNS)


def get_daily_hours_map(df: pd.DataFrame | None = None) -> dict[str, dict]:
    hours_df = load_daily_hours() if df is None else df
    result: dict[str, dict] = {}
    if not hours_df.empty:
        for _, row in hours_df.iterrows():
            result[str(row["date"])] = {
                "hours": round(float(row["hours"]), 2),
                "source": str(row["source"]) or "manual",
            }
    return result


def set_daily_hours(date_str: str, hours: float, source: str = "manual") -> None:
    bulk_set_daily_hours({date_str: hours}, source=source)


def bulk_set_daily_hours(updates: dict[str, float], source: str = "manual") -> int:
    """Upsert multiple date -> hours entries in a single write."""
    if not updates:
        return 0
    _ensure_dirs()
    df = load_daily_hours()
    existing = get_daily_hours_map(df)
    count = 0
    for date_str, hours in updates.items():
        clean_date = str(date_str).strip()
        if not clean_date:
            continue
        existing[clean_date] = {
            "hours": round(max(0.0, float(hours)), 2),
            "source": source,
        }
        count += 1
    if count > 0:
        rows = [
            {"date": day, "hours": info["hours"], "source": info["source"]}
            for day, info in sorted(existing.items())
        ]
        pd.DataFrame(rows, columns=DAILY_HOURS_COLUMNS).to_csv(DAILY_HOURS_CSV, index=False)
    return count


def merge_auto_daily_hours(estimated: dict[str, float]) -> int:
    """Save auto-estimated hours without overwriting manually edited dates."""
    if not estimated:
        return 0
    _ensure_dirs()
    df = load_daily_hours()
    existing = get_daily_hours_map(df)
    updated = 0
    for day, hrs in estimated.items():
        if day in existing and existing[day]["source"] == "manual":
            continue
        existing[day] = {"hours": round(max(0.0, float(hrs)), 2), "source": "auto"}
        updated += 1
    if updated > 0:
        rows = [
            {"date": day, "hours": info["hours"], "source": info["source"]}
            for day, info in sorted(existing.items())
        ]
        pd.DataFrame(rows, columns=DAILY_HOURS_COLUMNS).to_csv(DAILY_HOURS_CSV, index=False)
    return updated


def load_imported_income() -> tuple[pd.DataFrame, str | None]:
    _ensure_dirs()
    if os.path.exists(IMPORTED_INCOME_CSV):
        df = pd.read_csv(IMPORTED_INCOME_CSV)
        for col in IMPORTED_COLUMNS:
            if col not in df.columns:
                df[col] = ""
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
        for col in ("row_key", "date", "category", "description", "trip_id", "source_file"):
            df[col] = df[col].astype(object).fillna("").astype(str)
        sources = [s for s in df["source_file"].unique().tolist() if s]
        label = f"{len(sources)} import file(s)" if len(sources) > 1 else (sources[0] if sources else None)
        return df[IMPORTED_COLUMNS], label

    # One-time auto-seed from existing spark_earnings.xlsx or Downloads export
    seed_path = find_latest_earnings_file()
    if not seed_path:
        return pd.DataFrame(columns=IMPORTED_COLUMNS), None
    try:
        seeded, est_hours = _parse_spark_excel_with_hours(seed_path, source_name=os.path.basename(seed_path))
        if not seeded.empty:
            seeded = seeded.drop_duplicates(subset=["row_key"]).reset_index(drop=True)
            seeded.to_csv(IMPORTED_INCOME_CSV, index=False)
            merge_auto_daily_hours(est_hours)
        return seeded, os.path.basename(seed_path)
    except Exception:
        return pd.DataFrame(columns=IMPORTED_COLUMNS), None


def import_spark_excel(file_storage) -> tuple[int, int]:
    """Save uploaded Spark .xlsx, merge into imported_income.csv without duplicates.

    Also auto-estimates daily hours worked from Delivery timestamps without
    overwriting manually edited days. Returns (added_count, duplicate_count).
    """
    _ensure_dirs()
    source_name = os.path.basename(file_storage.filename or "spark_earnings.xlsx")
    file_storage.save(UPLOADED_EARNINGS_FILE)

    new_df, est_hours = _parse_spark_excel_with_hours(UPLOADED_EARNINGS_FILE, source_name=source_name)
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

    merge_auto_daily_hours(est_hours)

    return added_count, dup_count


def delete_imported_source(source_file: str) -> int:
    """Remove all imported Spark transactions belonging to a specific source_file label."""
    target = str(source_file or "").strip()
    if not target:
        return 0
    existing_df, _ = load_imported_income()
    if existing_df.empty:
        return 0
    mask = existing_df["source_file"].astype(str).str.strip() == target
    removed = int(mask.sum())
    if removed > 0:
        kept = existing_df[~mask].reset_index(drop=True)
        kept.to_csv(IMPORTED_INCOME_CSV, index=False)
    return removed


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
    """Create a zip archive containing all CSV logs, Spark Excel export, receipts, bank statements, and tax documents."""
    os.makedirs(BACKUPS_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    filename = f"{prefix}_{stamp}.zip"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in (
            EXPENSES_CSV,
            INCOME_CSV,
            IMPORTED_INCOME_CSV,
            DAILY_HOURS_CSV,
            MILEAGE_CSV,
            STATEMENTS_CSV,
            TAX_DOCS_CSV,
            UPLOADED_EARNINGS_FILE,
        ):
            if os.path.exists(path):
                zf.write(path, arcname=os.path.join("data", os.path.basename(path)))

        for folder, arc_prefix in (
            (RECEIPTS_DIR, "receipts"),
            (STATEMENTS_DIR, "statements"),
            (TAX_DOCS_DIR, "tax_documents"),
        ):
            if os.path.isdir(folder):
                for entry in os.listdir(folder):
                    full_path = os.path.join(folder, entry)
                    if os.path.isfile(full_path):
                        zf.write(full_path, arcname=os.path.join(arc_prefix, entry))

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

    for path in (
        EXPENSES_CSV,
        INCOME_CSV,
        IMPORTED_INCOME_CSV,
        DAILY_HOURS_CSV,
        MILEAGE_CSV,
        STATEMENTS_CSV,
        TAX_DOCS_CSV,
        UPLOADED_EARNINGS_FILE,
    ):
        if os.path.exists(path):
            os.remove(path)

    if clear_receipts:
        for folder in (RECEIPTS_DIR, STATEMENTS_DIR, TAX_DOCS_DIR):
            if os.path.isdir(folder):
                for entry in os.listdir(folder):
                    full_path = os.path.join(folder, entry)
                    if os.path.isfile(full_path):
                        os.remove(full_path)

    return backup_name


ALLOWED_BACKUP_DATA_FILES = {
    os.path.basename(EXPENSES_CSV): EXPENSES_CSV,
    os.path.basename(INCOME_CSV): INCOME_CSV,
    os.path.basename(IMPORTED_INCOME_CSV): IMPORTED_INCOME_CSV,
    os.path.basename(DAILY_HOURS_CSV): DAILY_HOURS_CSV,
    os.path.basename(MILEAGE_CSV): MILEAGE_CSV,
    os.path.basename(STATEMENTS_CSV): STATEMENTS_CSV,
    os.path.basename(TAX_DOCS_CSV): TAX_DOCS_CSV,
    os.path.basename(UPLOADED_EARNINGS_FILE): UPLOADED_EARNINGS_FILE,
}


def restore_backup_zip(file_storage) -> tuple[int, int, str]:
    """Safely restore data CSVs, Spark Excel export, receipts, bank statements, and tax documents from a backup .zip.

    Automatically saves a pre-restore safety backup first.
    Returns (data_files_restored, attachment_files_restored, safety_backup_filename).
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
        attachment_members: list[tuple[zipfile.ZipInfo, str]] = []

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
                    attachment_members.append((info, os.path.join(RECEIPTS_DIR, safe_base)))
            elif len(parts) == 2 and parts[0].lower() == "statements":
                safe_base = os.path.basename(base)
                if safe_base and safe_base not in (".", ".."):
                    attachment_members.append((info, os.path.join(STATEMENTS_DIR, safe_base)))
            elif len(parts) == 2 and parts[0].lower() == "tax_documents":
                safe_base = os.path.basename(base)
                if safe_base and safe_base not in (".", ".."):
                    attachment_members.append((info, os.path.join(TAX_DOCS_DIR, safe_base)))

        if not data_members and not attachment_members:
            raise ValueError(
                "No Be My Own Boss data, receipt, or statement files were found inside that .zip backup."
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

        for info, dest_path in attachment_members:
            with zf.open(info, "r") as src, open(dest_path, "wb") as dst:
                dst.write(src.read())

    return len(data_members), len(attachment_members), safety_backup
