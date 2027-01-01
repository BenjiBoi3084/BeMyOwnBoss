from __future__ import annotations

import io
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
import pandas as pd
from flask import (
    Flask,
    Response,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.middleware.proxy_fix import ProxyFix

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.config import (
    COMMUTE_PERCENTAGE_OPTIONS,
    DEFAULT_COMMUTE_PCT,
    EXPENSE_CATEGORIES,
    GEMINI_VISION_MODEL_IDS,
    GEMINI_VISION_MODELS,
    INCOME_CATEGORIES,
    IRS_MILEAGE_RATES,
    RECEIPTS_DIR,
    STATEMENTS_DIR,
    TAX_DOC_TYPES,
    TAX_DOCS_DIR,
)
from src.data_manager import (
    add_expense,
    add_income,
    add_mileage,
    add_statement,
    add_tax_document,
    attach_receipt_to_expense,
    bulk_set_daily_hours,
    bulk_update_mileage_commute,
    calc_deductible_amount,
    calc_mileage_deduction,
    clear_all_data,
    create_backup_zip,
    delete_expense,
    delete_imported_source,
    delete_income,
    delete_mileage,
    delete_statement,
    delete_tax_document,
    disable_dashboard_password,
    find_matching_unattached_expenses,
    get_auth_nonce,
    get_daily_hours_map,
    get_gemini_api_key,
    get_irs_mileage_rate,
    get_latest_odometer,
    get_or_create_secret_key,
    get_scanner_preferences,
    import_spark_excel,
    is_password_lock_enabled,
    load_daily_hours,
    load_expenses,
    load_imported_income,
    load_manual_income,
    load_mileage,
    load_statements,
    load_tax_documents,
    restore_backup_zip,
    save_receipt_file,
    save_scanner_preferences,
    save_statement_file,
    save_tax_document_file,
    set_daily_hours,
    set_dashboard_password,
    set_gemini_api_key,
    update_expense,
    update_mileage_commute,
    verify_dashboard_password,
)
from src.bulk_scanner import bulk_scanner
from src.receipt_scanner import scan_receipt
from src.tax_export import (
    build_accountant_packet_zip,
    build_tax_excel_bytes,
    collect_available_years,
    compute_tax_metrics,
    filter_df_by_year,
    filter_statements_by_year,
    filter_tax_docs_by_year,
)

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "5050"))
VALID_TABS = ("overview", "income", "mileage", "expenses", "documents")

app = Flask(
    __name__,
    template_folder=os.path.join(PROJECT_ROOT, "templates"),
)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.secret_key = get_or_create_secret_key()
app.config["MAX_CONTENT_LENGTH"] = 512 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)

_LOGIN_FAILURES: dict[str, list[float]] = {}
_LOGIN_MAX_FAILURES = 8
_LOGIN_WINDOW_SECONDS = 300
_PUBLIC_ENDPOINTS = {"login", "web_manifest", "app_icon", "static"}


def _client_ip() -> str:
    return (request.remote_addr or "local").strip()


def _is_login_rate_limited(ip: str) -> bool:
    now = time.monotonic()
    recent = [ts for ts in _LOGIN_FAILURES.get(ip, []) if now - ts < _LOGIN_WINDOW_SECONDS]
    _LOGIN_FAILURES[ip] = recent
    return len(recent) >= _LOGIN_MAX_FAILURES


def _record_login_failure(ip: str) -> None:
    now = time.monotonic()
    recent = [ts for ts in _LOGIN_FAILURES.get(ip, []) if now - ts < _LOGIN_WINDOW_SECONDS]
    recent.append(now)
    _LOGIN_FAILURES[ip] = recent


def _clear_login_failures(ip: str) -> None:
    _LOGIN_FAILURES.pop(ip, None)


def _safe_next_url(target: str) -> str:
    cleaned = (target or "").strip()
    if cleaned.startswith("/") and not cleaned.startswith("//") and not cleaned.startswith("/login"):
        return cleaned
    return url_for("dashboard")


def _is_session_authenticated() -> bool:
    if not is_password_lock_enabled():
        return True
    return (
        session.get("bmob_authenticated") is True
        and session.get("bmob_auth_nonce") == get_auth_nonce()
    )


@app.before_request
def require_login_if_enabled():
    if not is_password_lock_enabled():
        return None
    if request.endpoint in _PUBLIC_ENDPOINTS:
        return None
    if _is_session_authenticated():
        return None

    accept = request.headers.get("Accept", "")
    is_api_call = (
        request.is_json
        or request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or request.path.startswith("/bulk-receipts/")
        or request.path.startswith("/scan-receipt")
        or ("application/json" in accept and "text/html" not in accept)
    )
    if is_api_call:
        return jsonify({"ok": False, "error": "Dashboard is locked. Please reload and sign in."}), 401

    next_url = request.full_path.rstrip("?") if request.method == "GET" else "/"
    return redirect(url_for("login", next=_safe_next_url(next_url)))


@app.route("/login", methods=["GET", "POST"])
def login():
    if not is_password_lock_enabled() or _is_session_authenticated():
        return redirect(url_for("dashboard"))

    next_url = _safe_next_url(request.values.get("next", "/"))
    error = ""
    status_code = 200

    if request.method == "POST":
        ip = _client_ip()
        if _is_login_rate_limited(ip):
            error = "Too many failed attempts. Please wait a few minutes and try again."
            status_code = 429
        else:
            candidate = request.form.get("password", "")
            if verify_dashboard_password(candidate):
                _clear_login_failures(ip)
                session.clear()
                session["bmob_authenticated"] = True
                session["bmob_auth_nonce"] = get_auth_nonce()
                session.permanent = request.form.get("remember_me") == "on"
                return redirect(next_url)
            _record_login_failure(ip)
            error = "Incorrect password or PIN. Please try again."
            status_code = 401

    return render_template("login.html", error=error, next_url=next_url), status_code


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    if is_password_lock_enabled():
        return redirect(url_for("login"))
    return redirect(url_for("dashboard"))


@app.route("/settings/security", methods=["POST"])
def handle_security_settings():
    action = request.form.get("action", "set").strip().lower()
    lock_enabled = is_password_lock_enabled()

    if action == "disable":
        if not lock_enabled:
            flash("Password lock is already turned off.", "success")
            return _redirect_tab("overview")
        current_pw = request.form.get("current_password", "")
        if not verify_dashboard_password(current_pw):
            flash("Current password is incorrect — password lock was not disabled.", "error")
            return _redirect_tab("overview")
        disable_dashboard_password()
        session.clear()
        flash("Password lock disabled. Dashboard now opens without a login screen.", "success")
        return _redirect_tab("overview")

    if lock_enabled:
        current_pw = request.form.get("current_password", "")
        if not verify_dashboard_password(current_pw):
            flash("Current password is incorrect — password was not changed.", "error")
            return _redirect_tab("overview")

    new_pw = request.form.get("new_password", "")
    confirm_pw = request.form.get("confirm_password", "")
    if len(new_pw) < 4:
        flash("Password or PIN must be at least 4 characters long.", "error")
        return _redirect_tab("overview")
    if new_pw != confirm_pw:
        flash("New password and confirmation do not match.", "error")
        return _redirect_tab("overview")

    nonce = set_dashboard_password(new_pw)
    session["bmob_authenticated"] = True
    session["bmob_auth_nonce"] = nonce
    session.permanent = True
    if lock_enabled:
        flash("Dashboard password updated. Other signed-in devices will be asked to sign in again.", "success")
    else:
        flash("Password lock enabled! Any other device accessing this dashboard will need your password.", "success")
    return _redirect_tab("overview")


@app.route("/manifest.webmanifest")
def web_manifest():
    manifest = {
        "name": "Be My Own Boss — Gig Dashboard",
        "short_name": "MyOwnBoss",
        "description": "Local earnings, mileage, expenses, and tax dashboard for gig drivers.",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#0f172a",
        "theme_color": "#0f172a",
        "icons": [
            {
                "src": url_for("app_icon"),
                "sizes": "any",
                "type": "image/svg+xml",
                "purpose": "any maskable",
            }
        ],
    }
    return Response(json.dumps(manifest), mimetype="application/manifest+json")


@app.route("/app-icon.svg")
def app_icon():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">'
        '<rect width="512" height="512" rx="112" fill="#0f172a"/>'
        '<rect x="36" y="36" width="440" height="440" rx="88" fill="#1e293b" stroke="#38bdf8" stroke-width="14"/>'
        '<text x="256" y="295" text-anchor="middle" font-family="-apple-system,Segoe UI,sans-serif" '
        'font-weight="800" font-size="210" fill="#34d399">$</text>'
        '<text x="256" y="395" text-anchor="middle" font-family="-apple-system,Segoe UI,sans-serif" '
        'font-weight="700" font-size="54" letter-spacing="4" fill="#e2e8f0">BOSS</text>'
        '</svg>'
    )
    return Response(svg, mimetype="image/svg+xml")


def format_currency(value: float) -> str:
    return f"-${abs(value):,.2f}" if value < 0 else f"${value:,.2f}"


def format_miles(value: float) -> str:
    formatted = f"{float(value):,.2f}"
    if "." in formatted:
        formatted = formatted.rstrip("0").rstrip(".")
    return formatted


def format_short_date(date_str: str, include_year: bool = False) -> str:
    try:
        dt = datetime.strptime(str(date_str).strip(), "%Y-%m-%d")
        return dt.strftime("%m/%d/%Y") if include_year else dt.strftime("%m/%d")
    except ValueError:
        return str(date_str).strip()


def format_us_date(date_str: str) -> str:
    try:
        return datetime.strptime(str(date_str).strip(), "%Y-%m-%d").strftime("%m/%d/%Y")
    except ValueError:
        return str(date_str).strip()


def format_statement_period(period_str: str) -> str:
    cleaned = str(period_str or "").strip()
    if not cleaned:
        return "—"
    try:
        return datetime.strptime(cleaned, "%Y-%m").strftime("%b %Y")
    except ValueError:
        return cleaned


def most_recent_sunday() -> str:
    today = datetime.now().date()
    days_since_sunday = (today.weekday() + 1) % 7
    return (today - timedelta(days=days_since_sunday)).strftime("%Y-%m-%d")


def _redirect_tab(default_tab: str = "overview"):
    tab = (request.form.get("active_tab") or request.args.get("tab") or default_tab).strip().lower()
    year = (request.form.get("active_year") or request.args.get("year") or "").strip().lower()
    kwargs: dict[str, str] = {}
    if tab in VALID_TABS and tab != "overview":
        kwargs["tab"] = tab
    if year == "all" or re.fullmatch(r"20\d{2}", year):
        kwargs["year"] = year
    return redirect(url_for("dashboard", **kwargs))


def _decorate_bulk_status(status: dict) -> dict:
    for item in status.get("items", []):
        for m in item.get("matched_expenses") or []:
            m["date_display"] = format_us_date(m.get("date", ""))
            m["amount_display"] = format_currency(float(m.get("amount") or 0))
        linked = item.get("linked_expense")
        if isinstance(linked, dict):
            linked["date_display"] = format_us_date(linked.get("date", ""))
            linked["amount_display"] = format_currency(float(linked.get("amount") or 0))
    return status


app.jinja_env.filters["currency"] = format_currency
app.jinja_env.filters["miles"] = format_miles
app.jinja_env.filters["hours"] = format_miles
app.jinja_env.filters["us_date"] = format_us_date
app.jinja_env.filters["statement_period"] = format_statement_period


@app.route("/", methods=["GET"])
def dashboard():
    all_expenses_df = load_expenses()
    all_income_df = load_manual_income()
    all_imported_df, spark_source = load_imported_income()
    all_mileage_df = load_mileage()
    all_daily_hours_df = load_daily_hours()
    all_statements_df = load_statements()
    all_tax_docs_df = load_tax_documents()

    available_years, data_years = collect_available_years(
        all_expenses_df,
        all_income_df,
        all_imported_df,
        all_mileage_df,
        all_daily_hours_df,
        all_statements_df,
        all_tax_docs_df,
    )
    default_year = data_years[0] if data_years else str(datetime.now().year)
    req_year = request.args.get("year", "").strip().lower()
    if req_year == "all":
        selected_year = "all"
    elif re.fullmatch(r"20\d{2}", req_year):
        selected_year = req_year
        if selected_year not in available_years:
            available_years = sorted(set(available_years) | {selected_year}, reverse=True)
    else:
        selected_year = default_year

    # Filter datasets to the active tax year while preserving original CSV row indices
    expenses_df = filter_df_by_year(all_expenses_df, "date", selected_year)
    income_df = filter_df_by_year(all_income_df, "date", selected_year)
    imported_df = filter_df_by_year(all_imported_df, "date", selected_year)
    mileage_df = filter_df_by_year(all_mileage_df, "week_ending", selected_year)
    daily_hours_df = filter_df_by_year(all_daily_hours_df, "date", selected_year)
    statements_df = filter_statements_by_year(all_statements_df, selected_year)
    tax_docs_df = filter_tax_docs_by_year(all_tax_docs_df, selected_year)

    tax_metrics = compute_tax_metrics(expenses_df, income_df, imported_df, mileage_df, daily_hours_df)
    spark_total = tax_metrics["spark_total"]
    manual_income_total = tax_metrics["manual_total"]
    total_earnings = tax_metrics["gross_income"]
    total_expenses = tax_metrics["total_expenses_spent"]
    total_deductible_expenses = tax_metrics["total_deductible_expenses"]
    net_profit = tax_metrics["net_actual"]
    profit_margin = (net_profit / total_earnings * 100.0) if total_earnings > 0 else 0.0

    # Dynamic expense categories (include custom categories already in CSV across all years)
    expense_cats = list(EXPENSE_CATEGORIES)
    if not all_expenses_df.empty:
        for cat in all_expenses_df["category"].dropna().unique():
            if cat not in expense_cats:
                expense_cats.append(cat)

    # Dynamic imported income categories
    imported_cats = list(INCOME_CATEGORIES)
    if not imported_df.empty:
        for cat in imported_df["category"].dropna().unique():
            if cat and cat not in imported_cats:
                imported_cats.append(cat)

    # Chart 1: Expenses by Category
    if not expenses_df.empty:
        cat_totals = (
            expenses_df.groupby("category", as_index=False)["amount"]
            .sum()
            .sort_values("amount", ascending=False)
        )
        cat_chart_data = {
            "categories": cat_totals["category"].tolist(),
            "amounts": [round(float(v), 2) for v in cat_totals["amount"].tolist()],
        }
    else:
        cat_chart_data = {"categories": [], "amounts": []}

    # Chart 2: Overview (Earnings vs Expenses vs Net)
    overview_chart_data = {
        "labels": ["Spark Imports", "Manual Income", "Total Expenses", "Net Profit"],
        "values": [
            round(spark_total, 2),
            round(manual_income_total, 2),
            round(total_expenses, 2),
            round(net_profit, 2),
        ],
    }

    # Chart 4: Monthly Earnings vs Expenses & Net Profit
    monthly_chart_data = {
        "months": [m["label"] for m in tax_metrics["monthly_rows"]],
        "income": [m["income"] for m in tax_metrics["monthly_rows"]],
        "expenses": [m["expenses_spent"] for m in tax_metrics["monthly_rows"]],
        "net": [m["net_actual"] for m in tax_metrics["monthly_rows"]],
    }

    # Logged expenses (newest first, preserving original CSV index for edit/delete)
    expenses_rows = []
    for idx, row in expenses_df.iterrows():
        amt = float(row["amount"])
        bpct = int(row["business_pct"])
        expenses_rows.append(
            {
                "id": int(idx),
                "date": str(row["date"]),
                "category": str(row["category"]),
                "description": str(row["description"]),
                "amount": amt,
                "business_pct": bpct,
                "deductible_amount": calc_deductible_amount(amt, bpct),
                "receipt_filename": str(row["receipt_filename"]),
            }
        )
    expenses_rows.sort(key=lambda r: (r["date"], r["id"]), reverse=True)

    # Manual income (newest date first, preserving original CSV index for deletion)
    income_rows = []
    for idx, row in income_df.iterrows():
        income_rows.append(
            {
                "id": int(idx),
                "date": str(row["date"]),
                "category": str(row["category"]),
                "description": str(row["description"]),
                "amount": float(row["amount"]),
            }
        )
    income_rows.sort(key=lambda r: (r["date"], r["id"]), reverse=True)

    # Imported Spark income (newest first, Delivery before Tips on the same day)
    hours_map = get_daily_hours_map(all_daily_hours_df)
    total_hours = tax_metrics["total_hours"]
    gross_hourly = tax_metrics["gross_hourly"]
    net_hourly = tax_metrics["net_hourly_actual"]

    cat_priority = {"Delivery": 0, "Incentives": 1, "Other": 2, "Tips": 3}
    imported_rows = []
    if not imported_df.empty:
        days_with_non_tip = set(
            imported_df[imported_df["category"] != "Tips"]["date"].astype(str).tolist()
        )
        sorted_imp = imported_df.copy()
        sorted_imp["_cat_order"] = sorted_imp["category"].map(lambda c: cat_priority.get(str(c), 2))
        sorted_imp = sorted_imp.sort_values(["date", "_cat_order"], ascending=[False, True])
        seen_dates: set[str] = set()
        for _, row in sorted_imp.iterrows():
            d_str = str(row["date"])
            is_primary_for_day = bool(d_str) and d_str not in seen_dates
            if d_str:
                seen_dates.add(d_str)
            tips_only_day = bool(d_str) and d_str not in days_with_non_tip
            if d_str in hours_map:
                day_hours = hours_map[d_str]["hours"]
                hours_source = hours_map[d_str]["source"]
            else:
                day_hours = 0.0
                hours_source = "auto" if tips_only_day else "unset"
            imported_rows.append(
                {
                    "date": d_str,
                    "category": str(row["category"]),
                    "description": str(row["description"]),
                    "amount": float(row["amount"]),
                    "source_file": str(row["source_file"]),
                    "is_primary_for_day": is_primary_for_day,
                    "tips_only_day": tips_only_day,
                    "hours_worked": day_hours,
                    "hours_source": hours_source,
                }
            )

    # Weekly mileage (newest week_ending first, preserving CSV index for deletion)
    mileage_rows = []
    total_miles = 0
    total_commute_miles = 0.0
    total_business_miles = 0.0
    est_mileage_deduction = 0.0
    if not mileage_df.empty:
        for idx, row in mileage_df.iterrows():
            week_ending = str(row["week_ending"])
            t_miles = int(row["total_miles"])
            c_pct = int(row["commute_pct"])
            c_miles = float(row["commute_miles"])
            b_miles = float(row["business_miles"])
            rate = get_irs_mileage_rate(week_ending)
            deduction = calc_mileage_deduction(b_miles, rate)

            total_miles += t_miles
            total_commute_miles += c_miles
            total_business_miles += b_miles
            est_mileage_deduction += deduction

            odo_start_raw = str(row["odometer_start"]).strip()
            odo_end_raw = str(row["odometer_end"]).strip()
            odo_start = int(odo_start_raw) if odo_start_raw.isdigit() else None
            odo_end = int(odo_end_raw) if odo_end_raw.isdigit() else None

            mileage_rows.append(
                {
                    "id": int(idx),
                    "week_ending": week_ending,
                    "odometer_start": odo_start,
                    "odometer_end": odo_end,
                    "total_miles": t_miles,
                    "commute_pct": c_pct,
                    "commute_miles": c_miles,
                    "business_miles": b_miles,
                    "irs_rate": rate,
                    "est_deduction": deduction,
                    "notes": str(row["notes"]),
                }
            )
        mileage_rows.sort(key=lambda r: (r["week_ending"], r["id"]), reverse=True)

    # Always carry forward the latest odometer across all years so Jan 1 of a new year auto-fills
    latest_odometer = get_latest_odometer(all_mileage_df)

    # Chart 3: Weekly Mileage Trend (chronological, aggregated by week_ending)
    if not mileage_df.empty:
        weekly_totals = (
            mileage_df.groupby("week_ending", as_index=False)[["business_miles", "commute_miles", "total_miles"]]
            .sum()
            .sort_values("week_ending", ascending=True)
        )
        raw_weeks = weekly_totals["week_ending"].tolist()
        years = {str(d)[:4] for d in raw_weeks if len(str(d)) >= 4}
        multi_year = len(years) > 1
        mileage_chart_data = {
            "weeks": [format_short_date(d, include_year=multi_year) for d in raw_weeks],
            "business_miles": [round(float(v), 2) for v in weekly_totals["business_miles"].tolist()],
            "commute_miles": [round(float(v), 2) for v in weekly_totals["commute_miles"].tolist()],
            "total_miles": [int(v) for v in weekly_totals["total_miles"].tolist()],
        }
    else:
        mileage_chart_data = {"weeks": [], "business_miles": [], "commute_miles": [], "total_miles": []}

    active_tab = request.args.get("tab", "overview").strip().lower()
    if active_tab not in VALID_TABS:
        active_tab = "overview"

    top_expense_category = cat_chart_data["categories"][0] if cat_chart_data["categories"] else None
    top_expense_amount = cat_chart_data["amounts"][0] if cat_chart_data["amounts"] else 0.0
    scanner_prefs = get_scanner_preferences()
    bulk_status = _decorate_bulk_status(bulk_scanner.get_status(refresh_matches=True))
    gemini_model_labels = {mid: label.split(" (")[0] for mid, label in GEMINI_VISION_MODELS}
    active_gemini_model_short = gemini_model_labels.get(scanner_prefs["gemini_model"], scanner_prefs["gemini_model"])

    # Saved bank & card statements (newest period / newest upload first)
    statement_rows = []
    if not statements_df.empty:
        for idx, row in statements_df.iterrows():
            statement_rows.append(
                {
                    "id": int(idx),
                    "statement_period": str(row["statement_period"]),
                    "account_name": str(row["account_name"]),
                    "notes": str(row["notes"]),
                    "original_filename": str(row["original_filename"]) or str(row["filename"]),
                    "filename": str(row["filename"]),
                    "uploaded_at": str(row["uploaded_at"]),
                }
            )
        statement_rows.sort(
            key=lambda r: (r["statement_period"] or "", r["uploaded_at"] or "", r["id"]),
            reverse=True,
        )

    # Saved tax documents (1099s, W-2s, etc. — newest tax year / newest upload first)
    tax_doc_rows = []
    if not tax_docs_df.empty:
        for idx, row in tax_docs_df.iterrows():
            tax_doc_rows.append(
                {
                    "id": int(idx),
                    "tax_year": str(row["tax_year"]),
                    "doc_type": str(row["doc_type"]),
                    "issuer": str(row["issuer"]),
                    "notes": str(row["notes"]),
                    "original_filename": str(row["original_filename"]) or str(row["filename"]),
                    "filename": str(row["filename"]),
                    "uploaded_at": str(row["uploaded_at"]),
                }
            )
        tax_doc_rows.sort(
            key=lambda r: (r["tax_year"] or "", r["uploaded_at"] or "", r["id"]),
            reverse=True,
        )
    default_doc_year = selected_year if selected_year != "all" else str(datetime.now().year)

    # Summarize imported Spark sources (across all years) so users can remove old/superseded imports
    import_sources = []
    if not all_imported_df.empty:
        for src_name, grp in all_imported_df.groupby("source_file", dropna=False):
            src_label = str(src_name or "").strip()
            if not src_label:
                continue
            dates_nonempty = [d for d in grp["date"].astype(str).tolist() if d]
            import_sources.append(
                {
                    "source_file": src_label,
                    "count": int(len(grp)),
                    "total": round(float(grp["amount"].sum()), 2),
                    "min_date": min(dates_nonempty) if dates_nonempty else "",
                    "max_date": max(dates_nonempty) if dates_nonempty else "",
                }
            )

    # Manual expense picker uses all logged expenses so bulk review can match across years too
    expenses_picker = []
    for idx, row in all_expenses_df.iterrows():
        expenses_picker.append(
            {
                "id": int(idx),
                "date": str(row["date"]),
                "date_display": format_us_date(str(row["date"])),
                "category": str(row["category"]),
                "description": str(row["description"]),
                "amount": float(row["amount"]),
                "amount_display": format_currency(float(row["amount"])),
                "has_receipt": bool(str(row["receipt_filename"]).strip()),
            }
        )
    expenses_picker.sort(key=lambda r: (r["date"], r["id"]), reverse=True)
    # Unattached expenses first (newest date first), then already-attached expenses (newest date first)
    expenses_picker.sort(key=lambda r: (1 if r["has_receipt"] else 0))

    return render_template(
        "dashboard.html",
        active_tab=active_tab,
        selected_year=selected_year,
        available_years=available_years,
        tax_metrics=tax_metrics,
        tax_metrics_json=json.dumps(tax_metrics),
        gemini_configured=scanner_prefs["has_api_key"],
        password_lock_enabled=is_password_lock_enabled(),
        gemini_key_source=scanner_prefs["key_source"],
        scanner_engine=scanner_prefs["engine"],
        gemini_model=scanner_prefs["gemini_model"],
        gemini_model_short=active_gemini_model_short,
        gemini_models=GEMINI_VISION_MODELS,
        fallback_to_ocr=scanner_prefs["fallback_to_ocr"],
        bulk_status=bulk_status,
        bulk_status_json=json.dumps(bulk_status),
        expenses_picker_json=json.dumps(expenses_picker),
        today=datetime.now().strftime("%Y-%m-%d"),
        default_sunday=most_recent_sunday(),
        latest_odometer=latest_odometer,
        total_earnings=total_earnings,
        spark_total=spark_total,
        manual_income_total=manual_income_total,
        total_expenses=total_expenses,
        total_deductible_expenses=total_deductible_expenses,
        top_expense_category=top_expense_category,
        top_expense_amount=top_expense_amount,
        net_profit=net_profit,
        profit_margin=profit_margin,
        total_hours=total_hours,
        gross_hourly=gross_hourly,
        net_hourly=net_hourly,
        total_miles=total_miles,
        total_commute_miles=round(total_commute_miles, 2),
        total_business_miles=round(total_business_miles, 2),
        est_mileage_deduction=round(est_mileage_deduction, 2),
        spark_source=spark_source,
        import_sources=import_sources,
        expense_categories=expense_cats,
        income_categories=INCOME_CATEGORIES,
        imported_categories=imported_cats,
        commute_pct_options=COMMUTE_PERCENTAGE_OPTIONS,
        default_commute_pct=DEFAULT_COMMUTE_PCT,
        expenses_rows=expenses_rows,
        statement_rows=statement_rows,
        tax_doc_rows=tax_doc_rows,
        tax_doc_types=TAX_DOC_TYPES,
        default_doc_year=default_doc_year,
        income_rows=income_rows,
        imported_rows=imported_rows,
        mileage_rows=mileage_rows,
        cat_chart_json=json.dumps(cat_chart_data),
        overview_chart_json=json.dumps(overview_chart_data),
        monthly_chart_json=json.dumps(monthly_chart_data),
        mileage_chart_json=json.dumps(mileage_chart_data),
        irs_mileage_rates_json=json.dumps(IRS_MILEAGE_RATES),
    )


@app.route("/add-expense", methods=["POST"])
def handle_add_expense():
    category = request.form.get("category", "").strip()
    custom_category = request.form.get("custom_category", "").strip()
    if category == "__custom__" and custom_category:
        category = custom_category

    description = request.form.get("description", "").strip()
    date_str = request.form.get("date", "").strip() or datetime.now().strftime("%Y-%m-%d")

    try:
        amount = float(request.form.get("amount", "0"))
        if amount <= 0:
            raise ValueError("Amount must be greater than zero.")
    except ValueError:
        flash("Please enter a valid positive amount for the expense.", "error")
        return _redirect_tab("expenses")

    raw_bpct = request.form.get("business_pct", "100").strip()
    try:
        business_pct = int(round(float(raw_bpct))) if raw_bpct else 100
        if business_pct < 1 or business_pct > 100:
            raise ValueError("Out of range")
    except ValueError:
        flash("Business use percentage must be between 1% and 100%.", "error")
        return _redirect_tab("expenses")

    if not category or not description:
        flash("Category and description are required.", "error")
        return _redirect_tab("expenses")

    receipt_file = request.files.get("receipt")
    receipt_filename = save_receipt_file(receipt_file) if receipt_file and receipt_file.filename else ""

    add_expense(
        category=category,
        description=description,
        amount=amount,
        date_str=date_str,
        receipt_filename=receipt_filename,
        business_pct=business_pct,
    )
    pct_note = f" ({business_pct}% business → {format_currency(calc_deductible_amount(amount, business_pct))} deductible)" if business_pct < 100 else ""
    flash(f"Added expense: {category} — {format_currency(amount)}{pct_note}", "success")
    return _redirect_tab("expenses")


@app.route("/edit-expense/<int:row_id>", methods=["POST"])
def handle_edit_expense(row_id: int):
    category = request.form.get("category", "").strip()
    custom_category = request.form.get("custom_category", "").strip()
    if category == "__custom__" and custom_category:
        category = custom_category

    description = request.form.get("description", "").strip()
    date_str = request.form.get("date", "").strip()

    try:
        amount = float(request.form.get("amount", "0"))
        if amount <= 0:
            raise ValueError("Amount must be greater than zero.")
    except ValueError:
        flash("Please enter a valid positive amount for the expense.", "error")
        return _redirect_tab("expenses")

    raw_bpct = request.form.get("business_pct", "100").strip()
    try:
        business_pct = int(round(float(raw_bpct))) if raw_bpct else 100
        if business_pct < 1 or business_pct > 100:
            raise ValueError("Out of range")
    except ValueError:
        flash("Business use percentage must be between 1% and 100%.", "error")
        return _redirect_tab("expenses")

    if not date_str or not category or not description:
        flash("Date, category, and description are required to update an expense.", "error")
        return _redirect_tab("expenses")

    updated = update_expense(
        row_index=row_id,
        category=category,
        description=description,
        amount=amount,
        date_str=date_str,
        business_pct=business_pct,
    )
    if updated:
        pct_note = f" ({business_pct}% business)" if business_pct < 100 else ""
        flash(
            f"Updated expense: {format_us_date(updated['date'])} — {updated['category']} — "
            f"{updated['description']} ({format_currency(updated['amount'])}{pct_note}).",
            "success",
        )
    else:
        flash("Could not find that expense to update.", "error")
    return _redirect_tab("expenses")


@app.route("/add-income", methods=["POST"])
def handle_add_income():
    category = request.form.get("category", "").strip()
    description = request.form.get("description", "").strip()
    date_str = request.form.get("date", "").strip() or datetime.now().strftime("%Y-%m-%d")

    try:
        amount = float(request.form.get("amount", "0"))
        if amount <= 0:
            raise ValueError("Amount must be greater than zero.")
    except ValueError:
        flash("Please enter a valid positive amount for income.", "error")
        return _redirect_tab("income")

    if not category or not description:
        flash("Category and description are required.", "error")
        return _redirect_tab("income")

    add_income(
        category=category,
        description=description,
        amount=amount,
        date_str=date_str,
    )
    flash(f"Added income: {category} — {format_currency(amount)}", "success")
    return _redirect_tab("income")


@app.route("/delete-expense/<int:row_id>", methods=["POST"])
def handle_delete_expense(row_id: int):
    if delete_expense(row_id):
        flash("Expense removed.", "success")
    else:
        flash("Could not find that expense.", "error")
    return _redirect_tab("expenses")


@app.route("/delete-income/<int:row_id>", methods=["POST"])
def handle_delete_income(row_id: int):
    if delete_income(row_id):
        flash("Income entry removed.", "success")
    else:
        flash("Could not find that income entry.", "error")
    return _redirect_tab("income")


@app.route("/update-hours", methods=["POST"])
def handle_update_hours():
    date_str = request.form.get("date", "").strip()
    raw_hours = request.form.get("hours", "").strip()
    if not date_str:
        flash("A valid date is required to update hours worked.", "error")
        return _redirect_tab("income")
    try:
        hours_val = float(raw_hours)
        if hours_val < 0 or hours_val > 24:
            raise ValueError("Out of range")
    except ValueError:
        flash("Hours worked must be a number between 0 and 24.", "error")
        return _redirect_tab("income")

    set_daily_hours(date_str, hours_val, source="manual")
    flash(f"Updated hours worked for {format_us_date(date_str)} to {format_miles(hours_val)} hrs.", "success")
    return _redirect_tab("income")


@app.route("/update-all-hours", methods=["POST"])
def handle_update_all_hours():
    raw_payload = request.form.get("hours_json", "").strip()
    try:
        parsed = json.loads(raw_payload) if raw_payload else {}
        if not isinstance(parsed, dict):
            raise ValueError("Invalid payload")
    except ValueError:
        flash("Could not read hours updates.", "error")
        return _redirect_tab("income")

    cleaned: dict[str, float] = {}
    for date_str, raw_val in parsed.items():
        d_str = str(date_str).strip()
        if not d_str:
            continue
        try:
            hours_val = float(raw_val)
            if hours_val < 0 or hours_val > 24:
                raise ValueError("Out of range")
        except (ValueError, TypeError):
            flash(f"Invalid hours value for {format_us_date(d_str)} (must be between 0 and 24).", "error")
            return _redirect_tab("income")
        cleaned[d_str] = hours_val

    if not cleaned:
        flash("No unsaved hour changes to save.", "error")
        return _redirect_tab("income")

    saved_count = bulk_set_daily_hours(cleaned, source="manual")
    flash(f"Saved hours worked for {saved_count} day{'s' if saved_count != 1 else ''}.", "success")
    return _redirect_tab("income")


@app.route("/add-mileage", methods=["POST"])
def handle_add_mileage():
    week_ending = request.form.get("week_ending", "").strip() or most_recent_sunday()
    entry_mode = request.form.get("entry_mode", "odometer").strip()
    raw_commute_pct = request.form.get("commute_pct", str(DEFAULT_COMMUTE_PCT)).strip()
    notes = request.form.get("notes", "").strip()

    odometer_start = None
    odometer_end = None

    if entry_mode == "odometer":
        raw_start = request.form.get("odometer_start", "").strip()
        raw_end = request.form.get("odometer_end", "").strip()
        if not re.fullmatch(r"\d+", raw_start) or not re.fullmatch(r"\d+", raw_end):
            flash("Starting and ending odometer readings must be whole numbers (no decimals).", "error")
            return _redirect_tab("mileage")
        odometer_start = int(raw_start)
        odometer_end = int(raw_end)
        if odometer_end <= odometer_start:
            flash("Ending odometer must be greater than starting odometer.", "error")
            return _redirect_tab("mileage")
        total_miles = odometer_end - odometer_start
    else:
        raw_miles = request.form.get("total_miles", "").strip()
        if not re.fullmatch(r"\d+", raw_miles) or int(raw_miles) <= 0:
            flash("Total miles must be a positive whole number (no decimals).", "error")
            return _redirect_tab("mileage")
        total_miles = int(raw_miles)

    if not re.fullmatch(r"\d+", raw_commute_pct):
        flash("Please select a valid commute percentage in 5% increments.", "error")
        return _redirect_tab("mileage")

    commute_pct = int(raw_commute_pct)
    if commute_pct < 0 or commute_pct > 100 or commute_pct % 5 != 0:
        flash("Commute percentage must be between 0% and 100% in 5% increments.", "error")
        return _redirect_tab("mileage")

    entry = add_mileage(
        week_ending=week_ending,
        total_miles=total_miles,
        commute_pct=commute_pct,
        notes=notes,
        odometer_start=odometer_start,
        odometer_end=odometer_end,
    )
    odo_note = (
        f" [Odometer {odometer_start:,} → {odometer_end:,}]"
        if odometer_start is not None and odometer_end is not None
        else ""
    )
    flash(
        f"Logged {total_miles:,} miles{odo_note} for week ending {format_us_date(week_ending)} "
        f"({commute_pct}% commute → {format_miles(entry['business_miles'])} business mi).",
        "success",
    )
    return _redirect_tab("mileage")


@app.route("/delete-mileage/<int:row_id>", methods=["POST"])
def handle_delete_mileage(row_id: int):
    if delete_mileage(row_id):
        flash("Weekly mileage entry removed.", "success")
    else:
        flash("Could not find that mileage entry.", "error")
    return _redirect_tab("mileage")


@app.route("/update-mileage-commute/<int:row_id>", methods=["POST"])
def handle_update_mileage_commute(row_id: int):
    raw_pct = request.form.get("commute_pct", "").strip()
    if not re.fullmatch(r"\d+", raw_pct):
        flash("Please select a valid commute percentage in 5% increments.", "error")
        return _redirect_tab("mileage")
    commute_pct = int(raw_pct)
    if commute_pct < 0 or commute_pct > 100 or commute_pct % 5 != 0:
        flash("Commute percentage must be between 0% and 100% in 5% increments.", "error")
        return _redirect_tab("mileage")

    updated = update_mileage_commute(row_id, commute_pct)
    if updated:
        flash(
            f"Updated week ending {format_us_date(updated['week_ending'])} to {commute_pct}% commute "
            f"({format_miles(updated['business_miles'])} business mi).",
            "success",
        )
    else:
        flash("Could not find that mileage entry.", "error")
    return _redirect_tab("mileage")


@app.route("/update-all-mileage-commute", methods=["POST"])
def handle_update_all_mileage_commute():
    raw_payload = request.form.get("commute_json", "").strip()
    try:
        parsed = json.loads(raw_payload) if raw_payload else {}
        if not isinstance(parsed, dict):
            raise ValueError("Invalid payload")
    except ValueError:
        flash("Could not read commute percentage updates.", "error")
        return _redirect_tab("mileage")

    cleaned: dict[int, int] = {}
    for row_key, raw_val in parsed.items():
        try:
            row_id = int(str(row_key).strip())
            pct_val = int(str(raw_val).strip())
            if pct_val < 0 or pct_val > 100 or pct_val % 5 != 0:
                raise ValueError("Out of range")
        except (ValueError, TypeError):
            flash("Commute percentages must be between 0% and 100% in 5% increments.", "error")
            return _redirect_tab("mileage")
        cleaned[row_id] = pct_val

    if not cleaned:
        flash("No unsaved commute percentage changes to save.", "error")
        return _redirect_tab("mileage")

    saved_count = bulk_update_mileage_commute(cleaned)
    flash(f"Updated commute percentage for {saved_count} week{'s' if saved_count != 1 else ''}.", "success")
    return _redirect_tab("mileage")


@app.route("/upload-earnings", methods=["POST"])
def handle_upload_earnings():
    file = request.files.get("earnings_file")
    if not file or not file.filename.lower().endswith(".xlsx"):
        flash("Please choose a valid Spark .xlsx earnings export.", "error")
        return _redirect_tab("income")

    try:
        added, dups = import_spark_excel(file)
        if added == 0 and dups > 0:
            flash(f"No new transactions — all {dups} row(s) were already imported.", "success")
        elif added > 0:
            dup_note = f" ({dups} duplicate(s) skipped)" if dups > 0 else ""
            flash(f"Imported {added} new Spark transaction(s){dup_note}.", "success")
        else:
            flash("No valid transactions found in that Excel file.", "error")
    except Exception as exc:
        flash(f"Could not import Excel file: {exc}", "error")
    return _redirect_tab("income")


@app.route("/delete-import-source", methods=["POST"])
def handle_delete_import_source():
    source_file = request.form.get("source_file", "").strip()
    removed = delete_imported_source(source_file)
    if removed > 0:
        flash(f"Removed {removed} imported transaction(s) from '{source_file}'.", "success")
    else:
        flash("Could not find any imported transactions for that source file.", "error")
    return _redirect_tab("income")


@app.route("/export-expenses", methods=["GET"])
def export_expenses():
    year_param = request.args.get("year", "all").strip().lower()
    if year_param != "all" and not re.fullmatch(r"20\d{2}", year_param):
        year_param = "all"

    output, metrics = build_tax_excel_bytes(year_filter=year_param)
    if (
        metrics["gross_income"] == 0
        and metrics["total_expenses_spent"] == 0
        and metrics["total_miles"] == 0
    ):
        flash("No income, expenses, or weekly mileage to export for the selected year yet.", "error")
        return _redirect_tab("overview")

    year_tag = year_param if year_param != "all" else "AllYears"
    stamp = datetime.now().strftime("%Y-%m-%d")
    return send_file(
        output,
        as_attachment=True,
        download_name=f"BeMyOwnBoss_Tax_Summary_{year_tag}_{stamp}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.route("/export-accountant-packet", methods=["GET"])
def export_accountant_packet():
    year_param = request.args.get("year", "all").strip().lower()
    if year_param != "all" and not re.fullmatch(r"20\d{2}", year_param):
        year_param = "all"

    buf, filename = build_accountant_packet_zip(year_filter=year_param)
    return send_file(
        buf,
        as_attachment=True,
        download_name=filename,
        mimetype="application/zip",
    )


@app.route("/backup-data", methods=["GET"])
def backup_data():
    buf, filename = create_backup_zip(save_copy=True, prefix="BeMyOwnBoss_Backup")
    return send_file(
        buf,
        as_attachment=True,
        download_name=filename,
        mimetype="application/zip",
    )


@app.route("/restore-backup", methods=["POST"])
def handle_restore_backup():
    file = request.files.get("backup_zip")
    if not file or not file.filename.lower().endswith(".zip"):
        flash("Please select a valid Be My Own Boss .zip backup file.", "error")
        return _redirect_tab("overview")

    try:
        data_count, receipt_count, safety_name = restore_backup_zip(file)
        flash(
            f"Restored {data_count} data file(s) and {receipt_count} receipt(s). "
            f"Previous data backed up to backups/{safety_name}.",
            "success",
        )
    except Exception as exc:
        flash(f"Could not restore backup: {exc}", "error")
    return _redirect_tab("overview")


@app.route("/clear-all-data", methods=["POST"])
def handle_clear_all_data():
    clear_receipts = request.form.get("clear_receipts") == "on"
    backup_name = clear_all_data(clear_receipts=clear_receipts)
    receipt_note = " and receipts" if clear_receipts else " (receipts kept)"
    flash(
        f"All data cleared{receipt_note}. Safety backup saved to backups/{backup_name}.",
        "success",
    )
    return _redirect_tab("overview")


@app.route("/receipts/<path:filename>")
def serve_receipt(filename: str):
    return send_from_directory(RECEIPTS_DIR, filename)


@app.route("/statements/<path:filename>")
def serve_statement(filename: str):
    return send_from_directory(STATEMENTS_DIR, filename)


@app.route("/tax-documents/<path:filename>")
def serve_tax_document(filename: str):
    return send_from_directory(TAX_DOCS_DIR, filename)


@app.route("/upload-tax-document", methods=["POST"])
def handle_upload_tax_document():
    files = [f for f in request.files.getlist("tax_doc_files") if f and f.filename]
    if not files:
        flash("Please choose one or more tax document files to upload.", "error")
        return _redirect_tab("documents")

    tax_year = request.form.get("tax_year", "").strip()
    doc_type = request.form.get("doc_type", "1099-NEC").strip() or "Other Tax Document"
    issuer = request.form.get("issuer", "").strip()
    notes = request.form.get("notes", "").strip()

    saved_count = 0
    for f in files:
        saved_name, orig_name = save_tax_document_file(f)
        if saved_name:
            add_tax_document(
                filename=saved_name,
                original_filename=orig_name,
                tax_year=tax_year,
                doc_type=doc_type,
                issuer=issuer,
                notes=notes,
            )
            saved_count += 1

    if saved_count == 0:
        flash("No tax documents could be saved.", "error")
    else:
        flash(
            f"Saved {saved_count} tax document{'s' if saved_count != 1 else ''} ({doc_type}). "
            "Included automatically in Accountant Packet (.zip) and Backup All Data (.zip).",
            "success",
        )
    return _redirect_tab("documents")


@app.route("/delete-tax-document/<int:row_id>", methods=["POST"])
def handle_delete_tax_document(row_id: int):
    if delete_tax_document(row_id):
        flash("Tax document removed.", "success")
    else:
        flash("Could not find that tax document.", "error")
    return _redirect_tab("documents")


@app.route("/upload-statement", methods=["POST"])
def handle_upload_statement():
    files = [f for f in request.files.getlist("statement_files") if f and f.filename]
    if not files:
        flash("Please choose one or more bank or card statement files to upload.", "error")
        return _redirect_tab("documents")

    statement_period = request.form.get("statement_period", "").strip()
    account_name = request.form.get("account_name", "").strip()
    notes = request.form.get("notes", "").strip()

    saved_count = 0
    for f in files:
        saved_name, orig_name = save_statement_file(f)
        if saved_name:
            add_statement(
                filename=saved_name,
                original_filename=orig_name,
                statement_period=statement_period,
                account_name=account_name,
                notes=notes,
            )
            saved_count += 1

    if saved_count == 0:
        flash("No statement files could be saved.", "error")
    else:
        flash(
            f"Saved {saved_count} bank/card statement{'s' if saved_count != 1 else ''}. "
            "Included automatically in Accountant Packet (.zip) and Backup All Data (.zip).",
            "success",
        )
    return _redirect_tab("documents")


@app.route("/delete-statement/<int:row_id>", methods=["POST"])
def handle_delete_statement(row_id: int):
    if delete_statement(row_id):
        flash("Bank statement removed.", "success")
    else:
        flash("Could not find that bank statement.", "error")
    return _redirect_tab("documents")


@app.route("/scan-receipt", methods=["POST"])
def handle_scan_receipt():
    file = request.files.get("receipt")
    if not file or not file.filename:
        return jsonify({"ok": False, "error": "Please choose a receipt image or PDF first."}), 400

    file_bytes = file.read()
    if len(file_bytes) > 15 * 1024 * 1024:
        return jsonify({"ok": False, "error": "Receipt file is too large (15 MB max)."}), 400

    expenses_df = load_expenses()
    expense_cats = list(EXPENSE_CATEGORIES)
    if not expenses_df.empty:
        for cat in expenses_df["category"].dropna().unique():
            if cat and cat not in expense_cats:
                expense_cats.append(str(cat))

    api_key, _ = get_gemini_api_key()
    prefs = get_scanner_preferences()
    req_engine = request.form.get("engine", "").strip().lower()
    engine = req_engine if req_engine in ("gemini", "local_ocr") else prefs["engine"]
    req_model = request.form.get("gemini_model", "").strip()
    gemini_model = req_model if req_model in GEMINI_VISION_MODEL_IDS else prefs["gemini_model"]
    req_fallback = request.form.get("fallback_to_ocr")
    fallback_to_ocr = (
        req_fallback.lower() in ("1", "true", "on", "yes")
        if req_fallback is not None
        else prefs["fallback_to_ocr"]
    )
    try:
        result = scan_receipt(
            file_bytes,
            file.filename,
            expense_cats,
            api_key=api_key,
            engine=engine,
            fallback_to_ocr=fallback_to_ocr,
            model=gemini_model,
        )
        matches = find_matching_unattached_expenses(
            amount=result.get("amount"),
            date_str=result.get("date", ""),
            description=result.get("description", ""),
            category=result.get("category", ""),
        )
        for m in matches:
            m["date_display"] = format_us_date(m["date"])
            m["amount_display"] = format_currency(m["amount"])
        result["matched_expenses"] = matches
        return jsonify({"ok": True, **result})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.route("/attach-receipt/<int:row_id>", methods=["POST"])
def handle_attach_receipt(row_id: int):
    receipt_file = request.files.get("receipt")
    if not receipt_file or not receipt_file.filename:
        flash("Please choose a receipt file to attach.", "error")
        return _redirect_tab("expenses")

    receipt_filename = save_receipt_file(receipt_file)
    updated = attach_receipt_to_expense(row_id, receipt_filename, remove_old_file=True)
    if updated:
        verb = "Replaced receipt on" if updated.get("replaced_receipt") else "Linked receipt to"
        flash(
            f"{verb} existing expense: {format_us_date(updated['date'])} — "
            f"{updated['category']} — {updated['description']} ({format_currency(updated['amount'])}).",
            "success",
        )
    else:
        flash("Could not find that expense to attach the receipt.", "error")
    return _redirect_tab("expenses")


@app.route("/settings/gemini-key", methods=["POST"])
def handle_gemini_key_settings():
    action = request.form.get("action", "save").strip().lower()
    if action == "clear":
        set_gemini_api_key("")
        save_scanner_preferences(engine="local_ocr")
        flash("Saved Gemini API key removed. Receipt scanning switched to free Local OCR.", "success")
        return _redirect_tab("expenses")

    api_key = request.form.get("gemini_api_key", "").strip()
    selected_engine = request.form.get("scanner_engine", "").strip().lower()
    selected_model = request.form.get("gemini_model", "").strip()
    fallback_checked = request.form.get("fallback_to_ocr") == "on"

    if api_key:
        set_gemini_api_key(api_key)
        if selected_engine not in ("gemini", "local_ocr"):
            selected_engine = "gemini"

    has_key = bool(get_gemini_api_key()[0])
    if selected_engine == "gemini" and not has_key:
        flash("Please enter a Gemini API key to use Gemini AI (or select Local OCR).", "error")
        return _redirect_tab("expenses")

    prefs = save_scanner_preferences(
        engine=selected_engine if selected_engine in ("gemini", "local_ocr") else None,
        fallback_to_ocr=fallback_checked,
        gemini_model=selected_model if selected_model in GEMINI_VISION_MODEL_IDS else None,
    )
    engine_label = f"Gemini AI ({prefs['gemini_model']})" if prefs["engine"] == "gemini" else "Local OCR"
    fb_label = "with Local OCR fallback ON" if prefs["fallback_to_ocr"] else "with Local OCR fallback OFF"
    key_note = "API key saved locally. " if api_key else ""
    flash(f"{key_note}Receipt scanner set to {engine_label} ({fb_label}).", "success")
    return _redirect_tab("expenses")


@app.route("/bulk-receipts/upload", methods=["POST"])
def handle_bulk_receipts_upload():
    is_fetch = request.headers.get("X-Requested-With") == "fetch"
    files = request.files.getlist("receipts")
    valid_files = [f for f in files if f and f.filename]
    if not valid_files:
        if is_fetch:
            return jsonify({"ok": False, "error": "Please select one or more receipt images or PDFs."}), 400
        flash("Please select one or more receipt images or PDFs to bulk scan.", "error")
        return _redirect_tab("expenses")

    prefs = get_scanner_preferences()
    engine = request.form.get("engine", prefs["engine"]).strip().lower()
    if engine not in ("gemini", "local_ocr"):
        engine = prefs["engine"]
    req_model = request.form.get("gemini_model", "").strip()
    gemini_model = req_model if req_model in GEMINI_VISION_MODEL_IDS else prefs["gemini_model"]
    fallback_to_ocr = request.form.get("fallback_to_ocr") in ("on", "true", "1", "yes")
    skip_duplicates = request.form.get("skip_duplicates", "1") in ("on", "true", "1", "yes")
    split_multipage_pdf = request.form.get("split_multipage_pdf", "1") in ("on", "true", "1", "yes")
    replace_existing = request.form.get("replace_existing", "0") in ("on", "true", "1", "yes")
    auto_start = request.form.get("auto_start", "1") != "0"

    try:
        delay_seconds = int(request.form.get("delay_seconds", "6"))
    except ValueError:
        delay_seconds = 6

    if engine == "gemini" and not prefs["has_api_key"] and not fallback_to_ocr:
        msg = "Gemini AI is selected with OCR fallback OFF, but no Gemini API key is configured."
        if is_fetch:
            return jsonify({"ok": False, "error": msg}), 400
        flash(msg, "error")
        return _redirect_tab("expenses")

    save_scanner_preferences(engine=engine, fallback_to_ocr=fallback_to_ocr, gemini_model=gemini_model)
    added, skipped_dups, split_pages = bulk_scanner.enqueue_files(
        valid_files,
        engine=engine,
        fallback_to_ocr=fallback_to_ocr,
        delay_seconds=delay_seconds,
        auto_start=auto_start,
        gemini_model=gemini_model,
        skip_duplicates=skip_duplicates,
        split_multipage_pdf=split_multipage_pdf,
        replace_existing=replace_existing,
    )
    if is_fetch:
        return jsonify(
            {
                "ok": True,
                "added": added,
                "skipped_duplicates": skipped_dups,
                "split_pages": split_pages,
                "status": _decorate_bulk_status(bulk_scanner.get_status(refresh_matches=False)),
            }
        )

    if added == 0 and skipped_dups > 0:
        flash(f"All {skipped_dups} selected receipt(s) were already scanned or matched — 0 API calls used.", "success")
    elif added == 0:
        flash("No non-empty receipt files were queued.", "error")
    else:
        mode_name = "Gemini AI" if engine == "gemini" else "Local OCR"
        notes = []
        if split_pages > 0:
            notes.append(f"split multi-page PDF into {split_pages} pages")
        if skipped_dups:
            notes.append(f"{skipped_dups} duplicate(s) skipped")
        extra = f" ({'; '.join(notes)})" if notes else ""
        flash(f"Queued {added} receipt(s) for background scanning ({mode_name}){extra}.", "success")
    return _redirect_tab("expenses")


@app.route("/bulk-receipts/status", methods=["GET"])
def handle_bulk_receipts_status():
    return jsonify(_decorate_bulk_status(bulk_scanner.get_status(refresh_matches=True)))


@app.route("/bulk-receipts/pause", methods=["POST"])
def handle_bulk_receipts_pause():
    return jsonify(_decorate_bulk_status(bulk_scanner.pause()))


@app.route("/bulk-receipts/resume", methods=["POST"])
def handle_bulk_receipts_resume():
    data = request.get_json(silent=True) or request.form
    engine = str(data.get("engine", "")).strip().lower() or None
    req_model = str(data.get("gemini_model", "")).strip()
    gemini_model = req_model if req_model in GEMINI_VISION_MODEL_IDS else None
    fb_raw = data.get("fallback_to_ocr")
    fallback = None
    if fb_raw is not None:
        fallback = fb_raw if isinstance(fb_raw, bool) else str(fb_raw).lower() in ("1", "true", "on", "yes")
    rep_raw = data.get("replace_existing")
    replace_existing = None
    if rep_raw is not None:
        replace_existing = rep_raw if isinstance(rep_raw, bool) else str(rep_raw).lower() in ("1", "true", "on", "yes")
    delay_raw = data.get("delay_seconds")
    delay = int(delay_raw) if delay_raw is not None and str(delay_raw).isdigit() else None
    if engine in ("gemini", "local_ocr") or fallback is not None or gemini_model:
        save_scanner_preferences(engine=engine, fallback_to_ocr=fallback, gemini_model=gemini_model)
    return jsonify(
        _decorate_bulk_status(
            bulk_scanner.resume(
                engine=engine,
                fallback_to_ocr=fallback,
                delay_seconds=delay,
                gemini_model=gemini_model,
                replace_existing=replace_existing,
            )
        )
    )


@app.route("/bulk-receipts/rescan", methods=["POST"])
def handle_bulk_receipts_rescan():
    data = request.get_json(silent=True) or {}
    prefs = get_scanner_preferences()
    item_ids = data.get("item_ids") or []
    only_ocr_or_failed = bool(data.get("only_ocr_or_failed", False))

    engine = str(data.get("engine", "")).strip().lower() or prefs["engine"]
    if engine not in ("gemini", "local_ocr"):
        engine = prefs["engine"]
    req_model = str(data.get("gemini_model", "")).strip()
    gemini_model = req_model if req_model in GEMINI_VISION_MODEL_IDS else prefs["gemini_model"]

    fb_raw = data.get("fallback_to_ocr")
    fallback = (
        fb_raw
        if isinstance(fb_raw, bool)
        else (str(fb_raw).lower() in ("1", "true", "on", "yes") if fb_raw is not None else prefs["fallback_to_ocr"])
    )
    rep_raw = data.get("replace_existing")
    replace_existing = (
        rep_raw
        if isinstance(rep_raw, bool)
        else (str(rep_raw).lower() in ("1", "true", "on", "yes") if rep_raw is not None else None)
    )
    delay_raw = data.get("delay_seconds")
    delay = int(delay_raw) if delay_raw is not None and str(delay_raw).isdigit() else None

    if engine == "gemini" and not prefs["has_api_key"]:
        return jsonify({"ok": False, "error": "Add a Gemini API key in ☰ → Receipt Scanner first."}), 400

    save_scanner_preferences(engine=engine, fallback_to_ocr=fallback, gemini_model=gemini_model)
    requeued, status = bulk_scanner.rescan_items(
        item_ids=item_ids if isinstance(item_ids, list) else [],
        only_ocr_or_failed=only_ocr_or_failed,
        engine=engine,
        fallback_to_ocr=fallback,
        delay_seconds=delay,
        gemini_model=gemini_model,
        replace_existing=replace_existing,
    )
    if requeued == 0:
        return jsonify({"ok": False, "error": "No eligible review receipts found to re-scan."}), 400
    return jsonify({"ok": True, "requeued": requeued, "status": _decorate_bulk_status(status)})


@app.route("/bulk-receipts/cancel", methods=["POST"])
def handle_bulk_receipts_cancel():
    return jsonify(_decorate_bulk_status(bulk_scanner.cancel_queued()))


@app.route("/bulk-receipts/clear-done", methods=["POST"])
def handle_bulk_receipts_clear_done():
    return jsonify(_decorate_bulk_status(bulk_scanner.clear_completed()))


@app.route("/bulk-receipts/skip/<item_id>", methods=["POST"])
def handle_bulk_receipts_skip(item_id: str):
    bulk_scanner.skip_item(item_id)
    return jsonify(_decorate_bulk_status(bulk_scanner.get_status(refresh_matches=True)))


@app.route("/bulk-receipts/approve", methods=["POST"])
def handle_bulk_receipts_approve():
    payload = request.get_json(silent=True) or {}
    decisions = payload.get("decisions", [])
    if not isinstance(decisions, list) or not decisions:
        return jsonify({"ok": False, "error": "Select at least one receipt to approve."}), 400

    summary = bulk_scanner.approve_items(decisions)
    parts = []
    if summary["linked"]:
        parts.append(f"linked {summary['linked']} receipt(s)")
    if summary["added"]:
        parts.append(f"added {summary['added']} new expense(s)")
    if summary["skipped"]:
        parts.append(f"skipped {summary['skipped']}")
    if parts:
        flash("Bulk review saved: " + ", ".join(parts) + ".", "success")
    for err in summary["errors"][:3]:
        flash(err, "error")

    return jsonify(
        {
            "ok": True,
            "summary": summary,
            "status": _decorate_bulk_status(bulk_scanner.get_status(refresh_matches=True)),
        }
    )


@app.route("/bulk-receipts/preview/<item_id>", methods=["GET"])
def handle_bulk_receipts_preview(item_id: str):
    found = bulk_scanner.get_queue_file_path(item_id)
    if not found:
        return "Receipt preview not found.", 404
    directory, filename = found
    if filename.lower().endswith((".heic", ".heif")):
        try:
            from PIL import Image, ImageOps
            from src.receipt_scanner import ensure_heif_registered

            ensure_heif_registered()
            img = Image.open(os.path.join(directory, filename))
            img = ImageOps.exif_transpose(img).convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85)
            buf.seek(0)
            return send_file(buf, mimetype="image/jpeg")
        except Exception:
            pass
    return send_from_directory(directory, filename)


if __name__ == "__main__":
    app.run(host=HOST, port=PORT, debug=False, threaded=True)
