from __future__ import annotations

import base64
import io
import json
import mimetypes
import re
from datetime import datetime

from src.config import GEMINI_MODEL

_OCR_ENGINE = None
_HEIF_REGISTERED = False


def ensure_heif_registered() -> None:
    """Register pillow-heif opener once so PIL.Image.open supports iPhone .HEIC/.HEIF photos."""
    global _HEIF_REGISTERED
    if _HEIF_REGISTERED:
        return
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    _HEIF_REGISTERED = True

CATEGORY_KEYWORDS = {
    "Fuel": (
        "shell", "marathon", "exxon", "mobil", "chevron", "texaco", "bp ", "speedway",
        "circle k", "sunoco", "valero", "citgo", "casey", "sheetz", "wawa", "pilot",
        "love's", "loves", "quiktrip", "racetrac", "murphy", "costco gas", "sam's fuel",
        "unleaded", "regular", "midgrade", "premium", "diesel", "gallon", "gal ",
        "pump", "fuel", "gasoline", "gas station", "kroger fuel",
    ),
    "Maintenance": (
        "autozone", "o'reilly", "oreilly", "advance auto", "napa", "jiffy lube",
        "valvoline", "firestone", "goodyear", "discount tire", "meineke", "midas",
        "pep boys", "car wash", "carwash", "oil change", "tire", "brake", "wiper",
        "air filter", "oil filter", "mechanic", "repair", "alignment", "inspection",
        "take 5", "christian brothers", "service center",
    ),
    "Insurance": (
        "geico", "progressive", "state farm", "allstate", "usaa", "liberty mutual",
        "nationwide", "farmers", "travelers", "insurance", "policy", "premium",
    ),
    "Equipment": (
        "at&t", "att ", "verizon", "t-mobile", "tmobile", "apple", "best buy",
        "amazon", "charger", "cable", "phone mount", "dash cam", "dashcam",
        "insulated", "delivery bag", "cooler", "flashlight", "cart", "dolly",
        "wireless", "cell phone", "mobile bill",
    ),
}

NOISE_MERCHANT_PATTERNS = (
    r"^welcome",
    r"^thank\s+you",
    r"^receipt",
    r"^customer\s+copy",
    r"^merchant\s+copy",
    r"^store\s*#?\s*\d*",
    r"^\d{3}[-.\s]?\d{3}[-.\s]?\d{4}",
    r"^\d+\s+[a-z0-9.\s]+(st|street|rd|road|ave|avenue|blvd|dr|drive|ln|lane|hwy|pkwy)\b",
    r"^\d{1,2}[/-]\d{1,2}[/-]\d{2,4}",
    r"^[a-z\s]+,\s*[a-z]{2}\s+\d{5}",
)


def _get_ocr_engine():
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR

        _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def _guess_mime_type(filename: str) -> str:
    lower = (filename or "").lower()
    if lower.endswith(".heic"):
        return "image/heic"
    if lower.endswith(".heif"):
        return "image/heif"
    if lower.endswith(".pdf"):
        return "application/pdf"
    if lower.endswith(".png"):
        return "image/png"
    if lower.endswith(".webp"):
        return "image/webp"
    guessed, _ = mimetypes.guess_type(filename or "")
    if guessed:
        return guessed
    return "image/jpeg"


def _match_category(text: str, categories: list[str]) -> str:
    low = f" {text.lower()} "
    cat_lookup = {c.lower(): c for c in categories}
    for cat_name, keywords in CATEGORY_KEYWORDS.items():
        if cat_name.lower() in cat_lookup:
            if any(kw in low for kw in keywords):
                return cat_lookup[cat_name.lower()]
    return ""


def _parse_date_from_text(text: str) -> str:
    # YYYY-MM-DD
    for m in re.finditer(r"\b(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b", text):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return datetime(y, mo, d).strftime("%Y-%m-%d")
        except ValueError:
            pass

    # MM/DD/YYYY or MM-DD-YYYY or MM/DD/YY
    for m in re.finditer(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b", text):
        mo, d, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        if 2018 <= y <= 2035:
            try:
                return datetime(y, mo, d).strftime("%Y-%m-%d")
            except ValueError:
                pass

    # Mon DD, YYYY (e.g., Dec 14, 2026)
    month_pat = r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),?\s+(20\d{2})"
    m = re.search(month_pat, text, flags=re.IGNORECASE)
    if m:
        mon_abbr = m.group(1)[:3].title()
        try:
            return datetime.strptime(f"{mon_abbr} {m.group(2)} {m.group(3)}", "%b %d %Y").strftime("%Y-%m-%d")
        except ValueError:
            pass

    return ""


def _parse_amount_from_lines(lines: list[str]) -> float | None:
    money_re = re.compile(r"\$?\s*(\d{1,5}(?:,\d{3})*\.\d{2})\b")

    def extract_vals(line: str) -> list[float]:
        vals = []
        for m in money_re.finditer(line):
            try:
                v = float(m.group(1).replace(",", ""))
                if 0.01 <= v <= 50000:
                    vals.append(round(v, 2))
            except ValueError:
                pass
        return vals

    # Pass 1: Explicit TOTAL / AMOUNT DUE / BALANCE DUE lines (excluding SUBTOTAL)
    total_candidates: list[float] = []
    for idx, line in enumerate(lines):
        low = line.lower()
        if "subtotal" in low or "sub total" in low or "sub-total" in low or "savings" in low or "change" in low:
            continue
        if any(k in low for k in ("grand total", "amount due", "balance due", "total due", "total sale", "total")):
            vals = extract_vals(line)
            if not vals and idx + 1 < len(lines):
                vals = extract_vals(lines[idx + 1])
            total_candidates.extend(vals)
    if total_candidates:
        return max(total_candidates)

    # Pass 2: Payment card lines (VISA, MASTERCARD, DEBIT, CREDIT, PAID)
    card_candidates: list[float] = []
    for line in lines:
        low = line.lower()
        if any(k in low for k in ("visa", "mastercard", "amex", "discover", "debit", "credit", "paid", "charge")):
            card_candidates.extend(extract_vals(line))
    if card_candidates:
        return max(card_candidates)

    # Pass 3: Fallback to largest dollar amount on the receipt
    all_vals: list[float] = []
    for line in lines:
        low = line.lower()
        if any(k in low for k in ("gal", "mpg", "odometer", "mileage", "points", "rewards")):
            continue
        all_vals.extend(extract_vals(line))
    return max(all_vals) if all_vals else None


def _parse_merchant_from_lines(lines: list[str]) -> str:
    for line in lines[:8]:
        cleaned = re.sub(r"\s+", " ", line).strip(" -*#:|")
        if len(cleaned) < 2 or len(cleaned) > 48:
            continue
        low = cleaned.lower()
        if not any(ch.isalpha() for ch in cleaned):
            continue
        if any(re.search(pat, low) for pat in NOISE_MERCHANT_PATTERNS):
            continue
        # Clean all-caps merchant names nicely (keep short acronyms like BP, AT&T)
        if cleaned.isupper() and len(cleaned) > 4:
            cleaned = cleaned.title()
        return cleaned
    return ""


def _parse_receipt_text(lines: list[str], categories: list[str]) -> dict:
    full_text = "\n".join(lines)
    merchant = _parse_merchant_from_lines(lines)
    date_str = _parse_date_from_text(full_text)
    amount = _parse_amount_from_lines(lines)
    category = _match_category(f"{merchant} {full_text}", categories)

    return {
        "date": date_str,
        "amount": amount,
        "description": merchant,
        "category": category,
        "raw_text": full_text[:400],
    }


def _scan_pdf_with_local_ocr(file_bytes: bytes, categories: list[str]) -> dict:
    """Attempt free local reading of a single-page PDF via embedded scan image or text layer."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError(
            "PDF receipt scanning requires a Gemini API key (or install pypdf for local PDF reading)."
        ) from exc

    reader = PdfReader(io.BytesIO(file_bytes))
    if not reader.pages:
        raise ValueError("Uploaded PDF has no pages.")

    page = reader.pages[0]

    # 1. Try embedded text layer first (digital bills/invoices like AT&T, Amazon)
    extracted_text = (page.extract_text() or "").strip()
    text_lines = [ln.strip() for ln in extracted_text.splitlines() if ln.strip()]
    if len(text_lines) >= 3:
        parsed = _parse_receipt_text(text_lines, categories)
        if parsed.get("amount") or parsed.get("date"):
            parsed["engine"] = "local_ocr"
            parsed["warning"] = ""
            return parsed

    # 2. Try embedded scanned image (e.g., iPhone Files "Scan Documents" PDFs)
    try:
        page_images = list(page.images)
    except Exception:
        page_images = []

    if page_images:
        # Pick largest embedded image on the page
        largest = max(page_images, key=lambda im: len(im.data))
        return _scan_with_local_ocr(largest.data, largest.name or "page.jpg", categories)

    if text_lines:
        parsed = _parse_receipt_text(text_lines, categories)
        parsed["engine"] = "local_ocr"
        parsed["warning"] = ""
        return parsed

    raise ValueError(
        "Could not read text from this PDF locally — use Gemini AI for best PDF accuracy."
    )


def _scan_with_local_ocr(file_bytes: bytes, filename: str, categories: list[str]) -> dict:
    mime = _guess_mime_type(filename)
    if mime == "application/pdf":
        return _scan_pdf_with_local_ocr(file_bytes, categories)

    import numpy as np
    from PIL import Image, ImageOps

    ensure_heif_registered()
    img = Image.open(io.BytesIO(file_bytes))
    img = ImageOps.exif_transpose(img).convert("RGB")

    # Resize very large phone photos for faster OCR while preserving text clarity
    max_dim = 1800
    if max(img.size) > max_dim:
        img.thumbnail((max_dim, max_dim))

    engine = _get_ocr_engine()
    ocr_result, _ = engine(np.array(img))

    lines: list[str] = []
    if ocr_result:
        # Sort top-to-bottom by y coordinate, then left-to-right
        sorted_items = sorted(ocr_result, key=lambda item: (item[0][0][1], item[0][0][0]))
        for item in sorted_items:
            txt = str(item[1]).strip()
            if txt:
                lines.append(txt)

    if not lines:
        raise ValueError("Could not read any text from that image. Try a clearer, well-lit photo.")

    parsed = _parse_receipt_text(lines, categories)
    parsed["engine"] = "local_ocr"
    parsed["warning"] = ""
    return parsed


def _repair_us_date_year(date_str: str) -> str:
    """Fix occasional AI misparse of US MM/DD/YY as 20MM-DD-YY (e.g., 05/03/26 -> 2005-03-26)."""
    m = re.fullmatch(r"(20\d{2})-(\d{2})-(\d{2})", date_str)
    if not m:
        return date_str
    year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    current_yr_2d = datetime.now().year % 100
    # If year looks like 2001..2012 (actually a month) and day looks like 22..current_yr+1 (actually a 2-digit year)
    if 2001 <= year <= 2012 and 22 <= day <= current_yr_2d + 1:
        cand_year = 2000 + day
        cand_month = year - 2000
        cand_day = month
        try:
            return datetime(cand_year, cand_month, cand_day).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return date_str


def _normalize_gemini_result(raw: dict, categories: list[str], model: str = GEMINI_MODEL) -> dict:
    date_str = str(raw.get("date") or "").strip()
    if date_str:
        date_str = _parse_date_from_text(date_str) or (
            date_str if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str) else ""
        )
        if date_str:
            date_str = _repair_us_date_year(date_str)

    amount = None
    raw_amt = raw.get("amount")
    if raw_amt is not None and str(raw_amt).strip() != "":
        try:
            amt_val = round(float(str(raw_amt).replace("$", "").replace(",", "").strip()), 2)
            if amt_val > 0:
                amount = amt_val
        except ValueError:
            pass

    description = str(raw.get("description") or "").strip()[:80]
    raw_cat = str(raw.get("category") or "").strip()

    cat_lookup = {c.lower(): c for c in categories}
    category = cat_lookup.get(raw_cat.lower(), "")
    if not category:
        category = _match_category(f"{description} {raw_cat}", categories)

    return {
        "date": date_str,
        "amount": amount,
        "description": description,
        "category": category,
        "engine": "gemini",
        "model": model,
        "raw_text": "",
        "warning": "",
    }


def _prepare_image_for_gemini(file_bytes: bytes, mime_type: str) -> tuple[bytes, str]:
    """Convert HEIC/HEIF and resize/compress large photos to JPEG before uploading to Gemini."""
    if mime_type == "application/pdf":
        return file_bytes, mime_type
    try:
        from PIL import Image, ImageOps

        ensure_heif_registered()
        img = Image.open(io.BytesIO(file_bytes))
        img = ImageOps.exif_transpose(img).convert("RGB")
        max_dim = 1600
        is_heic = mime_type in ("image/heic", "image/heif")
        if is_heic or max(img.size) > max_dim or len(file_bytes) > 450_000:
            img.thumbnail((max_dim, max_dim))
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=85, optimize=True)
            return out.getvalue(), "image/jpeg"
    except Exception:
        pass
    return file_bytes, mime_type


def _scan_with_gemini(
    file_bytes: bytes,
    filename: str,
    categories: list[str],
    api_key: str,
    model: str | None = None,
) -> dict:
    from google import genai

    selected_model = (model or GEMINI_MODEL).strip() or GEMINI_MODEL
    mime_type = _guess_mime_type(filename)
    upload_bytes, upload_mime = _prepare_image_for_gemini(file_bytes, mime_type)
    allowed_cats = ", ".join(categories) if categories else "Fuel, Maintenance, Equipment, Insurance"
    prompt = (
        "Extract expense information from this US receipt for a delivery driver's business expense log. "
        "Return a JSON object with:\n"
        "- date: purchase date in YYYY-MM-DD format (empty string if unreadable). "
        "IMPORTANT: These are United States receipts, so numeric dates like 05/03/26 or 07/04/26 are ALWAYS MM/DD/YY "
        "(Month/Day/Year — for example, 05/03/26 is 2026-05-03 and 07/04/26 is 2026-07-04, NEVER DD/MM/YY or YY/MM/DD).\n"
        "- amount: final total paid as a positive number (e.g. 34.56; null if unreadable)\n"
        "- description: short, clean merchant name or concise expense description (e.g. 'Murphy USA', 'Shell gas fill-up', 'AutoZone wiper blades')\n"
        f"- category: best match from [{allowed_cats}] (or empty string if unsure)\n"
        "Use the final TOTAL paid (including tax), not subtotal or price per gallon."
    )

    schema = {
        "type": "object",
        "properties": {
            "date": {"type": "string", "description": "Purchase date in YYYY-MM-DD format, or empty string."},
            "amount": {"type": "number", "description": "Final total amount paid."},
            "description": {"type": "string", "description": "Short merchant name or concise description."},
            "category": {"type": "string", "description": f"Best category from: {allowed_cats}."},
        },
        "required": ["date", "amount", "description", "category"],
    }

    try:
        client = genai.Client(
            api_key=api_key,
            http_options={"timeout": 35_000, "retry_options": {"attempts": 1}},
        )
    except Exception:
        client = genai.Client(api_key=api_key, http_options={"timeout": 35_000})

    if hasattr(client, "interactions"):
        file_b64 = base64.b64encode(upload_bytes).decode("utf-8")
        media_block = {
            "type": "document" if upload_mime == "application/pdf" else "image",
            "data": file_b64,
            "mime_type": upload_mime,
        }
        interaction = client.interactions.create(
            model=selected_model,
            input=[
                {"type": "text", "text": prompt},
                media_block,
            ],
            generation_config={"thinking_level": "low"},
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
            store=False,
            timeout=35.0,
        )
        output_text = interaction.output_text or "{}"
    else:
        # Compatibility path for Python 3.9 environments running google-genai 1.x
        from google.genai import types

        parts = [
            prompt,
            types.Part.from_bytes(data=upload_bytes, mime_type=upload_mime),
        ]
        try:
            response = client.models.generate_content(
                model=selected_model,
                contents=parts,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema,
                    thinking_config=types.ThinkingConfig(thinking_budget=256),
                ),
            )
        except Exception:
            response = client.models.generate_content(
                model=selected_model,
                contents=parts,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema,
                ),
            )
        output_text = response.text or "{}"

    raw = json.loads(output_text)
    if not isinstance(raw, dict):
        raise ValueError("Unexpected response format from Gemini.")
    return _normalize_gemini_result(raw, categories, model=selected_model)


def is_service_unavailable_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("503", "unavailable", "overloaded", "bad gateway", "502", "504"))


def is_rate_limit_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in ("429", "resource_exhausted", "rate limit", "quota", "too many requests")
    )


def is_daily_quota_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in ("per day", "daily", "requestsperday", "rpd", "day limit")
    )


def scan_receipt(
    file_bytes: bytes,
    filename: str,
    categories: list[str],
    api_key: str = "",
    engine: str = "auto",
    fallback_to_ocr: bool = True,
    model: str | None = None,
) -> dict:
    """Scan a receipt image/PDF using Gemini Vision or local OCR.

    - engine='local_ocr': always uses offline local OCR.
    - engine='gemini': uses Gemini Vision (requires api_key); falls back to local OCR
      only if fallback_to_ocr=True and the file is an image.
    - engine='auto': uses Gemini if api_key is set, otherwise local OCR.
    """
    if not file_bytes:
        raise ValueError("Uploaded receipt file is empty.")

    selected = (engine or "auto").strip().lower()
    if selected == "local_ocr":
        return _scan_with_local_ocr(file_bytes, filename, categories)

    use_gemini = selected == "gemini" or (selected == "auto" and bool(api_key.strip()))
    if use_gemini:
        if not api_key.strip():
            if fallback_to_ocr:
                res = _scan_with_local_ocr(file_bytes, filename, categories)
                res["warning"] = "No Gemini API key configured; used local OCR instead."
                return res
            raise ValueError("Gemini AI is selected, but no Gemini API key is configured.")
        try:
            return _scan_with_gemini(
                file_bytes,
                filename,
                categories,
                api_key.strip(),
                model=model,
            )
        except Exception as exc:
            if not fallback_to_ocr:
                raise
            fallback = _scan_with_local_ocr(file_bytes, filename, categories)
            fallback["warning"] = f"Gemini unavailable ({exc}); fell back to local OCR."
            return fallback

    return _scan_with_local_ocr(file_bytes, filename, categories)
