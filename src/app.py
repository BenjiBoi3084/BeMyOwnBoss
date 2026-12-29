import io
import json
import os
import re
import sys
from datetime import datetime, timedelta
import pandas as pd
from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    url_for,
)

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.config import (
    COMMUTE_PERCENTAGE_OPTIONS,
    DEFAULT_COMMUTE_PCT,
    EXPENSE_CATEGORIES,
    INCOME_CATEGORIES,
    IRS_MILEAGE_RATES,
    RECEIPTS_DIR,
)
from src.data_manager import (
    add_expense,
    add_income,
    add_mileage,
    attach_receipt_to_expense,
    bulk_set_daily_hours,
    calc_mileage_deduction,
    clear_all_data,
    create_backup_zip,
    delete_expense,
    delete_income,
    delete_mileage,
    find_matching_unattached_expenses,
    get_daily_hours_map,
    get_gemini_api_key,
    get_irs_mileage_rate,
    get_latest_odometer,
    import_spark_excel,
    load_daily_hours,
    load_expenses,
    load_imported_income,
    load_manual_income,
    load_mileage,
    restore_backup_zip,
    save_receipt_file,
    set_daily_hours,
    set_gemini_api_key,
)
from src.receipt_scanner import scan_receipt

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "5050"))
VALID_TABS = ("overview", "income", "mileage", "expenses")

app = Flask(
    __name__,
    template_folder=os.path.join(PROJECT_ROOT, "templates"),
)
app.secret_key = "be-my-own-boss-local-key"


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


def most_recent_sunday() -> str:
    today = datetime.now().date()
    days_since_sunday = (today.weekday() + 1) % 7
    return (today - timedelta(days=days_since_sunday)).strftime("%Y-%m-%d")


def _redirect_tab(default_tab: str = "overview"):
    tab = (request.form.get("active_tab") or request.args.get("tab") or default_tab).strip().lower()
    if tab not in VALID_TABS or tab == "overview":
        return redirect(url_for("dashboard"))
    return redirect(url_for("dashboard", tab=tab))


app.jinja_env.filters["currency"] = format_currency
app.jinja_env.filters["miles"] = format_miles
app.jinja_env.filters["hours"] = format_miles
app.jinja_env.filters["us_date"] = format_us_date


@app.route("/", methods=["GET"])
def dashboard():
    expenses_df = load_expenses()
    income_df = load_manual_income()
    imported_df, spark_source = load_imported_income()
    mileage_df = load_mileage()

    spark_total = float(imported_df["amount"].sum()) if not imported_df.empty else 0.0
    manual_income_total = float(income_df["amount"].sum()) if not income_df.empty else 0.0
    total_earnings = spark_total + manual_income_total
    total_expenses = float(expenses_df["amount"].sum()) if not expenses_df.empty else 0.0
    net_profit = total_earnings - total_expenses
    profit_margin = (net_profit / total_earnings * 100.0) if total_earnings > 0 else 0.0

    # Dynamic expense categories (include custom categories already in CSV)
    expense_cats = list(EXPENSE_CATEGORIES)
    if not expenses_df.empty:
        for cat in expenses_df["category"].dropna().unique():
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

    # Logged expenses (newest first, preserving CSV index for deletion)
    expenses_rows = []
    for idx, row in expenses_df.iterrows():
        expenses_rows.append(
            {
                "id": int(idx),
                "date": str(row["date"]),
                "category": str(row["category"]),
                "description": str(row["description"]),
                "amount": float(row["amount"]),
                "receipt_filename": str(row["receipt_filename"]),
            }
        )
    expenses_rows.reverse()

    # Manual income (newest first, preserving CSV index for deletion)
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
    income_rows.reverse()

    # Imported Spark income (newest first, Delivery before Tips on the same day)
    daily_hours_df = load_daily_hours()
    hours_map = get_daily_hours_map(daily_hours_df)
    total_hours = round(float(daily_hours_df["hours"].sum()), 2) if not daily_hours_df.empty else 0.0
    gross_hourly = round(total_earnings / total_hours, 2) if total_hours > 0 else 0.0
    net_hourly = round(net_profit / total_hours, 2) if total_hours > 0 else 0.0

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

    latest_odometer = get_latest_odometer(mileage_df)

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
    gemini_key, gemini_key_source = get_gemini_api_key()

    return render_template(
        "dashboard.html",
        active_tab=active_tab,
        gemini_configured=bool(gemini_key),
        gemini_key_source=gemini_key_source,
        today=datetime.now().strftime("%Y-%m-%d"),
        default_sunday=most_recent_sunday(),
        latest_odometer=latest_odometer,
        total_earnings=total_earnings,
        spark_total=spark_total,
        manual_income_total=manual_income_total,
        total_expenses=total_expenses,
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
        expense_categories=expense_cats,
        income_categories=INCOME_CATEGORIES,
        imported_categories=imported_cats,
        commute_pct_options=COMMUTE_PERCENTAGE_OPTIONS,
        default_commute_pct=DEFAULT_COMMUTE_PCT,
        expenses_rows=expenses_rows,
        income_rows=income_rows,
        imported_rows=imported_rows,
        mileage_rows=mileage_rows,
        cat_chart_json=json.dumps(cat_chart_data),
        overview_chart_json=json.dumps(overview_chart_data),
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
    )
    flash(f"Added expense: {category} — {format_currency(amount)}", "success")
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


@app.route("/export-expenses", methods=["GET"])
def export_expenses():
    expenses_df = load_expenses()
    mileage_df = load_mileage()
    if expenses_df.empty and mileage_df.empty:
        flash("No expenses or weekly mileage to export yet.", "error")
        return redirect(url_for("dashboard"))

    if not expenses_df.empty:
        export_df = expenses_df.sort_values("date", ascending=True).copy()
        export_df["date"] = export_df["date"].apply(format_us_date)
        export_df = export_df.rename(
            columns={
                "date": "Date",
                "category": "Category",
                "description": "Description",
                "amount": "Amount ($)",
                "receipt_filename": "Receipt File",
            }
        )
        summary_df = (
            export_df.groupby("Category", as_index=False)["Amount ($)"]
            .agg(Count="count", Total="sum")
            .sort_values("Total", ascending=False)
        )
        grand_total = pd.DataFrame(
            [
                {
                    "Category": "TOTAL",
                    "Count": int(summary_df["Count"].sum()),
                    "Total": round(float(summary_df["Total"].sum()), 2),
                }
            ]
        )
        summary_df = pd.concat([summary_df, grand_total], ignore_index=True)
    else:
        export_df = pd.DataFrame(
            columns=["Date", "Category", "Description", "Amount ($)", "Receipt File"]
        )
        summary_df = pd.DataFrame(columns=["Category", "Count", "Total"])

    if not mileage_df.empty:
        sorted_m = mileage_df.sort_values("week_ending", ascending=True).copy()
        sorted_m["IRS Rate ($/mi)"] = sorted_m["week_ending"].apply(get_irs_mileage_rate)
        sorted_m["Est. Deduction ($)"] = [
            calc_mileage_deduction(b, r)
            for b, r in zip(sorted_m["business_miles"], sorted_m["IRS Rate ($/mi)"])
        ]
        mileage_export_df = pd.DataFrame(
            {
                "Week Ending": sorted_m["week_ending"].apply(format_us_date),
                "Start Odometer": [int(v) if str(v).isdigit() else "" for v in sorted_m["odometer_start"]],
                "End Odometer": [int(v) if str(v).isdigit() else "" for v in sorted_m["odometer_end"]],
                "Total Miles": sorted_m["total_miles"],
                "Commute (%)": sorted_m["commute_pct"],
                "Commute Miles": sorted_m["commute_miles"],
                "Business Miles": sorted_m["business_miles"],
                "IRS Rate ($/mi)": sorted_m["IRS Rate ($/mi)"],
                "Est. Deduction ($)": sorted_m["Est. Deduction ($)"],
                "Notes": sorted_m["notes"],
            }
        )
        mileage_total = pd.DataFrame(
            [
                {
                    "Week Ending": "TOTAL",
                    "Start Odometer": "",
                    "End Odometer": "",
                    "Total Miles": int(mileage_export_df["Total Miles"].sum()),
                    "Commute (%)": "",
                    "Commute Miles": round(float(mileage_export_df["Commute Miles"].sum()), 2),
                    "Business Miles": round(float(mileage_export_df["Business Miles"].sum()), 2),
                    "IRS Rate ($/mi)": "",
                    "Est. Deduction ($)": round(float(mileage_export_df["Est. Deduction ($)"].sum()), 2),
                    "Notes": "",
                }
            ]
        )
        mileage_export_df = pd.concat([mileage_export_df, mileage_total], ignore_index=True)
    else:
        mileage_export_df = pd.DataFrame(
            columns=[
                "Week Ending",
                "Start Odometer",
                "End Odometer",
                "Total Miles",
                "Commute (%)",
                "Commute Miles",
                "Business Miles",
                "IRS Rate ($/mi)",
                "Est. Deduction ($)",
                "Notes",
            ]
        )

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        export_df.to_excel(writer, sheet_name="All Expenses", index=False)
        summary_df.to_excel(writer, sheet_name="Tax Summary", index=False)
        mileage_export_df.to_excel(writer, sheet_name="Weekly Mileage", index=False)

        for sheet_name in ("All Expenses", "Tax Summary", "Weekly Mileage"):
            ws = writer.sheets[sheet_name]
            for col in ws.columns:
                max_len = max(len(str(cell.value or "")) for cell in col)
                ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 42)
            for row in ws.iter_rows(min_row=2):
                for cell in row:
                    header = ws.cell(row=1, column=cell.column).value
                    if header in ("Amount ($)", "Total", "Est. Deduction ($)"):
                        cell.number_format = "$#,##0.00"
                    elif header == "IRS Rate ($/mi)" and isinstance(cell.value, (int, float)):
                        cell.number_format = "$#,##0.000"
                    elif header in ("Start Odometer", "End Odometer", "Total Miles") and isinstance(cell.value, (int, float)):
                        cell.number_format = "#,##0"
                    elif header in ("Commute Miles", "Business Miles") and isinstance(cell.value, (int, float)):
                        cell.number_format = "#,##0.##"

    output.seek(0)
    stamp = datetime.now().strftime("%Y-%m-%d")
    return send_file(
        output,
        as_attachment=True,
        download_name=f"BeMyOwnBoss_Tax_Expenses_{stamp}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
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
    try:
        result = scan_receipt(file_bytes, file.filename, expense_cats, api_key=api_key)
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
    updated = attach_receipt_to_expense(row_id, receipt_filename)
    if updated:
        flash(
            f"Linked receipt to existing expense: {format_us_date(updated['date'])} — "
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
        flash("Saved Gemini API key removed. Receipt scanning will use free local OCR.", "success")
    else:
        api_key = request.form.get("gemini_api_key", "").strip()
        if not api_key:
            flash("Please paste a valid Gemini API key.", "error")
            return _redirect_tab("expenses")
        set_gemini_api_key(api_key)
        flash("Gemini API key saved locally (in data/settings.json). Receipt scanning now uses Gemini AI!", "success")
    return _redirect_tab("expenses")


if __name__ == "__main__":
    app.run(host=HOST, port=PORT, debug=False)
