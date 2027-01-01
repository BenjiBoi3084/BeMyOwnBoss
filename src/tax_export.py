from __future__ import annotations

import io
import os
import re
import zipfile
from datetime import datetime
import pandas as pd

from src.config import RECEIPTS_DIR, STATEMENTS_DIR, TAX_DOCS_DIR, VEHICLE_EXPENSE_CATEGORIES
from src.data_manager import (
    calc_deductible_amount,
    calc_mileage_deduction,
    get_irs_mileage_rate,
    load_daily_hours,
    load_expenses,
    load_imported_income,
    load_manual_income,
    load_mileage,
    load_statements,
    load_tax_documents,
)


def extract_year(date_str: str) -> str:
    m = re.match(r"^(20\d{2})", str(date_str or "").strip())
    return m.group(1) if m else ""


def extract_month(date_str: str) -> str:
    m = re.match(r"^(20\d{2}-\d{2})", str(date_str or "").strip())
    return m.group(1) if m else ""


def format_us_date_str(date_str: str) -> str:
    try:
        return datetime.strptime(str(date_str).strip(), "%Y-%m-%d").strftime("%m/%d/%Y")
    except ValueError:
        return str(date_str).strip()


def format_month_label(ym: str) -> str:
    try:
        return datetime.strptime(ym, "%Y-%m").strftime("%b %Y")
    except ValueError:
        return ym


def is_vehicle_category(category: str) -> bool:
    return str(category or "").strip().lower() in VEHICLE_EXPENSE_CATEGORIES


def filter_df_by_year(df: pd.DataFrame, date_col: str, year: str) -> pd.DataFrame:
    """Filter a DataFrame to a specific 4-digit year while preserving original CSV row indices."""
    if df.empty or not year or year == "all":
        return df.copy()
    mask = df[date_col].astype(str).str.startswith(f"{year}-") | (df[date_col].astype(str).str[:4] == year)
    return df[mask].copy()


def filter_statements_by_year(df: pd.DataFrame, year: str) -> pd.DataFrame:
    if df.empty or not year or year == "all":
        return df.copy()
    period_match = df["statement_period"].astype(str).str.startswith(year)
    blank_period = df["statement_period"].astype(str).str.strip() == ""
    uploaded_match = df["uploaded_at"].astype(str).str.startswith(year)
    return df[period_match | (blank_period & uploaded_match)].copy()


def filter_tax_docs_by_year(df: pd.DataFrame, year: str) -> pd.DataFrame:
    if df.empty or not year or year == "all":
        return df.copy()
    yr_match = df["tax_year"].astype(str).str.strip() == year
    blank_yr = df["tax_year"].astype(str).str.strip() == ""
    uploaded_match = df["uploaded_at"].astype(str).str.startswith(year)
    return df[yr_match | (blank_yr & uploaded_match)].copy()


def collect_available_years(
    expenses_df: pd.DataFrame,
    income_df: pd.DataFrame,
    imported_df: pd.DataFrame,
    mileage_df: pd.DataFrame,
    hours_df: pd.DataFrame,
    statements_df: pd.DataFrame,
    tax_docs_df: pd.DataFrame | None = None,
) -> tuple[list[str], list[str]]:
    """Return (all_selectable_years_desc, data_years_desc)."""
    data_years: set[str] = set()
    sources = [
        (expenses_df, "date"),
        (income_df, "date"),
        (imported_df, "date"),
        (mileage_df, "week_ending"),
        (hours_df, "date"),
        (statements_df, "statement_period"),
    ]
    if tax_docs_df is not None:
        sources.append((tax_docs_df, "tax_year"))
    for df, col in sources:
        if not df.empty and col in df.columns:
            for val in df[col].dropna().astype(str):
                yr = extract_year(val)
                if yr:
                    data_years.add(yr)

    current_year = str(datetime.now().year)
    all_years = sorted(data_years | {current_year}, reverse=True)
    return all_years, sorted(data_years, reverse=True)


def compute_tax_metrics(
    expenses_df: pd.DataFrame,
    income_df: pd.DataFrame,
    imported_df: pd.DataFrame,
    mileage_df: pd.DataFrame,
    hours_df: pd.DataFrame,
) -> dict:
    """Compute Schedule C summary, monthly P&L, and IRS quarterly tax breakdown."""
    spark_total = round(float(imported_df["amount"].sum()), 2) if not imported_df.empty else 0.0
    manual_total = round(float(income_df["amount"].sum()), 2) if not income_df.empty else 0.0
    gross_income = round(spark_total + manual_total, 2)

    total_expenses_spent = 0.0
    total_deductible_expenses = 0.0
    vehicle_deductible_expenses = 0.0
    non_vehicle_deductible_expenses = 0.0

    monthly: dict[str, dict] = {}

    def _ensure_month(ym: str) -> dict:
        if ym not in monthly:
            monthly[ym] = {
                "month": ym,
                "label": format_month_label(ym),
                "income": 0.0,
                "tips": 0.0,
                "expenses_spent": 0.0,
                "expenses_deductible": 0.0,
                "vehicle_deductible": 0.0,
                "non_vehicle_deductible": 0.0,
                "business_miles": 0.0,
                "mileage_deduction": 0.0,
                "hours": 0.0,
            }
        return monthly[ym]

    # Income by month (also track qualified voluntary customer tips separately for 2025-2028 IRC §224)
    qualified_tips_total = 0.0
    for df in (imported_df, income_df):
        if not df.empty:
            for _, row in df.iterrows():
                amt = round(float(row["amount"]), 2)
                is_tip = str(row.get("category", "")).strip().lower() == "tips"
                if is_tip and amt > 0:
                    qualified_tips_total += amt
                ym = extract_month(str(row["date"]))
                if ym:
                    m = _ensure_month(ym)
                    m["income"] += amt
                    if is_tip and amt > 0:
                        m["tips"] += amt

    # Expenses (gross spent & business-use deductible)
    if not expenses_df.empty:
        for _, row in expenses_df.iterrows():
            amt = round(float(row["amount"]), 2)
            bpct = int(row["business_pct"]) if "business_pct" in row else 100
            ded = calc_deductible_amount(amt, bpct)
            cat = str(row["category"]).strip()
            is_veh = is_vehicle_category(cat)

            total_expenses_spent += amt
            total_deductible_expenses += ded
            if is_veh:
                vehicle_deductible_expenses += ded
            else:
                non_vehicle_deductible_expenses += ded

            ym = extract_month(str(row["date"]))
            if ym:
                m = _ensure_month(ym)
                m["expenses_spent"] += amt
                m["expenses_deductible"] += ded
                if is_veh:
                    m["vehicle_deductible"] += ded
                else:
                    m["non_vehicle_deductible"] += ded

    # Mileage & IRS deduction
    total_miles = 0
    total_commute_miles = 0.0
    total_business_miles = 0.0
    est_mileage_deduction = 0.0
    odo_starts: list[int] = []
    odo_ends: list[int] = []

    if not mileage_df.empty:
        sorted_m = mileage_df.sort_values("week_ending", ascending=True)
        for _, row in sorted_m.iterrows():
            wk = str(row["week_ending"]).strip()
            t_mi = int(row["total_miles"])
            c_mi = float(row["commute_miles"])
            b_mi = float(row["business_miles"])
            rate = get_irs_mileage_rate(wk)
            ded = calc_mileage_deduction(b_mi, rate)

            total_miles += t_mi
            total_commute_miles += c_mi
            total_business_miles += b_mi
            est_mileage_deduction += ded

            os_raw = str(row["odometer_start"]).strip()
            oe_raw = str(row["odometer_end"]).strip()
            if os_raw.isdigit():
                odo_starts.append(int(os_raw))
            if oe_raw.isdigit():
                odo_ends.append(int(oe_raw))

            ym = extract_month(wk)
            if ym:
                m = _ensure_month(ym)
                m["business_miles"] += b_mi
                m["mileage_deduction"] += ded

    # Hours worked
    total_hours = 0.0
    if not hours_df.empty:
        for _, row in hours_df.iterrows():
            hrs = float(row["hours"])
            total_hours += hrs
            ym = extract_month(str(row["date"]))
            if ym:
                _ensure_month(ym)["hours"] += hrs

    total_expenses_spent = round(total_expenses_spent, 2)
    total_deductible_expenses = round(total_deductible_expenses, 2)
    vehicle_deductible_expenses = round(vehicle_deductible_expenses, 2)
    non_vehicle_deductible_expenses = round(non_vehicle_deductible_expenses, 2)
    total_commute_miles = round(total_commute_miles, 2)
    total_business_miles = round(total_business_miles, 2)
    est_mileage_deduction = round(est_mileage_deduction, 2)
    total_hours = round(total_hours, 2)
    qualified_tips_total = round(qualified_tips_total, 2)

    net_actual = round(gross_income - total_deductible_expenses, 2)
    net_std_mileage = round(gross_income - non_vehicle_deductible_expenses - est_mileage_deduction, 2)
    tip_deduction_cap = 25000.0
    max_tip_deduction_std_mileage = round(min(qualified_tips_total, tip_deduction_cap, max(0.0, net_std_mileage)), 2)
    max_tip_deduction_actual = round(min(qualified_tips_total, tip_deduction_cap, max(0.0, net_actual)), 2)
    recommended_vehicle_method = (
        "Standard Mileage" if est_mileage_deduction >= vehicle_deductible_expenses else "Actual Vehicle Expenses"
    )
    vehicle_savings_diff = round(abs(est_mileage_deduction - vehicle_deductible_expenses), 2)

    monthly_rows = []
    for ym in sorted(monthly.keys()):
        m = monthly[ym]
        inc = round(m["income"], 2)
        tips_mo = round(m["tips"], 2)
        exp_sp = round(m["expenses_spent"], 2)
        exp_ded = round(m["expenses_deductible"], 2)
        non_veh = round(m["non_vehicle_deductible"], 2)
        mi_ded = round(m["mileage_deduction"], 2)
        monthly_rows.append(
            {
                "month": ym,
                "label": m["label"],
                "income": inc,
                "tips": tips_mo,
                "expenses_spent": exp_sp,
                "expenses_deductible": exp_ded,
                "non_vehicle_deductible": non_veh,
                "business_miles": round(m["business_miles"], 2),
                "mileage_deduction": mi_ded,
                "hours": round(m["hours"], 2),
                "net_actual": round(inc - exp_ded, 2),
                "net_std_mileage": round(inc - non_veh - mi_ded, 2),
            }
        )

    # IRS estimated tax quarters (Q1: Jan-Mar, Q2: Apr-May, Q3: Jun-Aug, Q4: Sep-Dec)
    quarter_defs = [
        ("Q1", "Jan–Mar", "Apr 15", {1, 2, 3}),
        ("Q2", "Apr–May", "Jun 15", {4, 5}),
        ("Q3", "Jun–Aug", "Sep 15", {6, 7, 8}),
        ("Q4", "Sep–Dec", "Jan 15", {9, 10, 11, 12}),
    ]
    quarterly_rows = []
    for q_code, span, due, months_set in quarter_defs:
        q_inc = 0.0
        q_tips = 0.0
        q_ded_all = 0.0
        q_non_veh = 0.0
        q_mi_ded = 0.0
        for mr in monthly_rows:
            try:
                mo_num = int(mr["month"].split("-")[1])
            except (ValueError, IndexError):
                continue
            if mo_num in months_set:
                q_inc += mr["income"]
                q_tips += mr["tips"]
                q_ded_all += mr["expenses_deductible"]
                q_non_veh += mr["non_vehicle_deductible"]
                q_mi_ded += mr["mileage_deduction"]
        quarterly_rows.append(
            {
                "quarter": q_code,
                "span": span,
                "due": due,
                "income": round(q_inc, 2),
                "tips": round(q_tips, 2),
                "net_actual": round(q_inc - q_ded_all, 2),
                "net_std_mileage": round(q_inc - q_non_veh - q_mi_ded, 2),
            }
        )

    business_use_mileage_pct = round((total_business_miles / total_miles) * 100.0, 1) if total_miles > 0 else 0.0

    return {
        "spark_total": spark_total,
        "manual_total": manual_total,
        "gross_income": gross_income,
        "qualified_tips_total": qualified_tips_total,
        "max_tip_deduction_std_mileage": max_tip_deduction_std_mileage,
        "max_tip_deduction_actual": max_tip_deduction_actual,
        "total_expenses_spent": total_expenses_spent,
        "total_deductible_expenses": total_deductible_expenses,
        "vehicle_deductible_expenses": vehicle_deductible_expenses,
        "non_vehicle_deductible_expenses": non_vehicle_deductible_expenses,
        "total_miles": total_miles,
        "total_commute_miles": total_commute_miles,
        "total_business_miles": total_business_miles,
        "business_use_mileage_pct": business_use_mileage_pct,
        "est_mileage_deduction": est_mileage_deduction,
        "start_odometer": min(odo_starts) if odo_starts else None,
        "end_odometer": max(odo_ends) if odo_ends else None,
        "total_hours": total_hours,
        "gross_hourly": round(gross_income / total_hours, 2) if total_hours > 0 else 0.0,
        "net_hourly_actual": round(net_actual / total_hours, 2) if total_hours > 0 else 0.0,
        "net_actual": net_actual,
        "net_std_mileage": net_std_mileage,
        "recommended_vehicle_method": recommended_vehicle_method,
        "vehicle_savings_diff": vehicle_savings_diff,
        "monthly_rows": monthly_rows,
        "quarterly_rows": quarterly_rows,
    }


def _safe_packet_receipt_name(row: pd.Series, used_names: set[str]) -> str:
    """Create a clean, accountant-friendly filename like 2026-06-12_Fuel_Walmart_27.99.pdf."""
    orig = str(row.get("receipt_filename", "")).strip()
    ext = os.path.splitext(orig)[1].lower() or ".jpg"
    dt = re.sub(r"[^0-9-]", "", str(row.get("date", ""))) or "undated"
    cat = re.sub(r"[^A-Za-z0-9]+", "", str(row.get("category", "")))[:18] or "Expense"
    desc = re.sub(r"[^A-Za-z0-9]+", "_", str(row.get("description", ""))).strip("_")[:28] or "Receipt"
    amt = f"{float(row.get('amount', 0)):.2f}"
    base = f"{dt}_{cat}_{desc}_{amt}"
    candidate = f"{base}{ext}"
    counter = 2
    while candidate.lower() in used_names:
        candidate = f"{base}_{counter}{ext}"
        counter += 1
    used_names.add(candidate.lower())
    return candidate


def _safe_packet_tax_doc_name(row: pd.Series, used_names: set[str]) -> str:
    """Create a clean, accountant-friendly tax doc filename like 2026_1099-NEC_Walmart_Spark.pdf."""
    orig = str(row.get("filename", "")).strip()
    ext = os.path.splitext(orig)[1].lower() or ".pdf"
    yr = re.sub(r"[^0-9]", "", str(row.get("tax_year", ""))) or "TaxDoc"
    dtype = re.sub(r"[^A-Za-z0-9-]+", "_", str(row.get("doc_type", ""))).strip("_")[:24] or "Document"
    issuer = re.sub(r"[^A-Za-z0-9]+", "_", str(row.get("issuer", ""))).strip("_")[:28]
    if not issuer:
        orig_stem = os.path.splitext(str(row.get("original_filename", "")))[0]
        issuer = re.sub(r"[^A-Za-z0-9]+", "_", orig_stem).strip("_")[:28] or "File"
    base = f"{yr}_{dtype}_{issuer}"
    candidate = f"{base}{ext}"
    counter = 2
    while candidate.lower() in used_names:
        candidate = f"{base}_{counter}{ext}"
        counter += 1
    used_names.add(candidate.lower())
    return candidate


def build_tax_excel_bytes(
    year_filter: str = "all",
    receipt_name_map: dict[int, str] | None = None,
    tax_doc_name_map: dict[int, str] | None = None,
) -> tuple[io.BytesIO, dict]:
    """Build a multi-sheet Schedule C-ready Excel workbook for the selected tax year."""
    expenses_df = filter_df_by_year(load_expenses(), "date", year_filter)
    income_df = filter_df_by_year(load_manual_income(), "date", year_filter)
    imported_df, _ = load_imported_income()
    imported_df = filter_df_by_year(imported_df, "date", year_filter)
    mileage_df = filter_df_by_year(load_mileage(), "week_ending", year_filter)
    hours_df = filter_df_by_year(load_daily_hours(), "date", year_filter)
    statements_df = filter_statements_by_year(load_statements(), year_filter)
    tax_docs_df = filter_tax_docs_by_year(load_tax_documents(), year_filter)

    metrics = compute_tax_metrics(expenses_df, income_df, imported_df, mileage_df, hours_df)
    year_label = year_filter if (year_filter and year_filter != "all") else "All Years"

    # Sheet 1: Schedule C Summary
    sched_rows = [
        {"Section": "REPORT INFO", "Item": "Tax Year", "Amount / Value": year_label, "Notes": f"Generated {datetime.now().strftime('%m/%d/%Y')}"},
        {"Section": "GROSS INCOME", "Item": "Spark Imported Earnings", "Amount / Value": metrics["spark_total"], "Notes": f"{len(imported_df)} imported transaction(s)"},
        {"Section": "GROSS INCOME", "Item": "Manual Income Entries", "Amount / Value": metrics["manual_total"], "Notes": f"{len(income_df)} manual entry(s)"},
        {"Section": "GROSS INCOME", "Item": "TOTAL GROSS INCOME (Schedule C Line 1)", "Amount / Value": metrics["gross_income"], "Notes": "Cross-check against 1099-NEC / 1099-K"},
        {"Section": "QUALIFIED TIPS (2025–2028)", "Item": "Qualified Customer Tips (Spark + Manual)", "Amount / Value": metrics["qualified_tips_total"], "Notes": "Voluntary customer tips only (excludes base delivery pay & incentives)"},
        {"Section": "QUALIFIED TIPS (2025–2028)", "Item": "Est. Federal Tip Deduction (Std Mileage, $25K & Net cap)", "Amount / Value": metrics["max_tip_deduction_std_mileage"], "Notes": "Federal income tax deduction only (2025–2028); 15.3% SE tax still applies — confirm with CPA"},
        {"Section": "QUALIFIED TIPS (2025–2028)", "Item": "Est. Federal Tip Deduction (Actual Exp., $25K & Net cap)", "Amount / Value": metrics["max_tip_deduction_actual"], "Notes": "Federal income tax deduction only (2025–2028); 15.3% SE tax still applies — confirm with CPA"},
        {"Section": "", "Item": "", "Amount / Value": "", "Notes": ""},
        {"Section": "VEHICLE DEDUCTION COMPARISON", "Item": "Option A: IRS Standard Mileage Deduction", "Amount / Value": metrics["est_mileage_deduction"], "Notes": f"{metrics['total_business_miles']:,.2f} business mi (date-aware IRS rates)"},
        {"Section": "VEHICLE DEDUCTION COMPARISON", "Item": "Option B: Actual Vehicle Expenses (Deductible)", "Amount / Value": metrics["vehicle_deductible_expenses"], "Notes": "Fuel, Maintenance, Insurance (after Business %)"},
        {"Section": "VEHICLE DEDUCTION COMPARISON", "Item": "Higher Vehicle Method", "Amount / Value": metrics["recommended_vehicle_method"], "Notes": f"Larger deduction by ${metrics['vehicle_savings_diff']:,.2f} (confirm with CPA)"},
        {"Section": "", "Item": "", "Amount / Value": "", "Notes": ""},
        {"Section": "OTHER BUSINESS EXPENSES", "Item": "Non-Vehicle Business Expenses (Deductible)", "Amount / Value": metrics["non_vehicle_deductible_expenses"], "Notes": "Equipment, Phone, Supplies (deductible under either vehicle method)"},
        {"Section": "OTHER BUSINESS EXPENSES", "Item": "All Logged Expenses (Total Spent)", "Amount / Value": metrics["total_expenses_spent"], "Notes": "Before Business % adjustments"},
        {"Section": "OTHER BUSINESS EXPENSES", "Item": "All Logged Expenses (Deductible Total)", "Amount / Value": metrics["total_deductible_expenses"], "Notes": "After Business % adjustments"},
        {"Section": "", "Item": "", "Amount / Value": "", "Notes": ""},
        {"Section": "EST. NET PROFIT (SCHEDULE C)", "Item": "Est. Net Profit — Using Standard Mileage", "Amount / Value": metrics["net_std_mileage"], "Notes": "Gross Income - Non-Vehicle Expenses - Standard Mileage"},
        {"Section": "EST. NET PROFIT (SCHEDULE C)", "Item": "Est. Net Profit — Using Actual Expenses", "Amount / Value": metrics["net_actual"], "Notes": "Gross Income - All Deductible Expenses"},
        {"Section": "", "Item": "", "Amount / Value": "", "Notes": ""},
        {"Section": "SCHEDULE C PART IV (VEHICLE)", "Item": "Starting Odometer (Year)", "Amount / Value": metrics["start_odometer"] if metrics["start_odometer"] is not None else "", "Notes": "Earliest recorded reading"},
        {"Section": "SCHEDULE C PART IV (VEHICLE)", "Item": "Ending Odometer (Year)", "Amount / Value": metrics["end_odometer"] if metrics["end_odometer"] is not None else "", "Notes": "Latest recorded reading"},
        {"Section": "SCHEDULE C PART IV (VEHICLE)", "Item": "Total Miles Driven", "Amount / Value": metrics["total_miles"], "Notes": f"{len(mileage_df)} logged week(s)"},
        {"Section": "SCHEDULE C PART IV (VEHICLE)", "Item": "Business Miles", "Amount / Value": metrics["total_business_miles"], "Notes": f"{metrics['business_use_mileage_pct']:.1f}% business use"},
        {"Section": "SCHEDULE C PART IV (VEHICLE)", "Item": "Commute / Personal Miles", "Amount / Value": metrics["total_commute_miles"], "Notes": "Excluded from business deduction"},
        {"Section": "HOURS & PRODUCTIVITY", "Item": "Total Hours Worked", "Amount / Value": metrics["total_hours"], "Notes": f"Gross ${metrics['gross_hourly']:,.2f}/hr · Net ${metrics['net_hourly_actual']:,.2f}/hr"},
    ]
    sched_df = pd.DataFrame(sched_rows)

    # Sheet 2: Monthly P&L
    if metrics["monthly_rows"]:
        monthly_df = pd.DataFrame(
            [
                {
                    "Month": m["label"],
                    "Gross Income ($)": m["income"],
                    "Total Expenses ($)": m["expenses_spent"],
                    "Deductible Expenses ($)": m["expenses_deductible"],
                    "Business Miles": m["business_miles"],
                    "Est. Mileage Deduction ($)": m["mileage_deduction"],
                    "Hours Worked": m["hours"],
                    "Net Profit — Std Mileage ($)": m["net_std_mileage"],
                    "Net Profit — Actual ($)": m["net_actual"],
                }
                for m in metrics["monthly_rows"]
            ]
        )
        monthly_total = pd.DataFrame(
            [
                {
                    "Month": "TOTAL",
                    "Gross Income ($)": metrics["gross_income"],
                    "Total Expenses ($)": metrics["total_expenses_spent"],
                    "Deductible Expenses ($)": metrics["total_deductible_expenses"],
                    "Business Miles": metrics["total_business_miles"],
                    "Est. Mileage Deduction ($)": metrics["est_mileage_deduction"],
                    "Hours Worked": metrics["total_hours"],
                    "Net Profit — Std Mileage ($)": metrics["net_std_mileage"],
                    "Net Profit — Actual ($)": metrics["net_actual"],
                }
            ]
        )
        monthly_df = pd.concat([monthly_df, monthly_total], ignore_index=True)
    else:
        monthly_df = pd.DataFrame(
            columns=[
                "Month",
                "Gross Income ($)",
                "Total Expenses ($)",
                "Deductible Expenses ($)",
                "Business Miles",
                "Est. Mileage Deduction ($)",
                "Hours Worked",
                "Net Profit — Std Mileage ($)",
                "Net Profit — Actual ($)",
            ]
        )

    # Sheet 3: Income Summary
    inc_rows = []
    if not imported_df.empty:
        grp = imported_df.groupby("category", as_index=False)["amount"].agg(Count="count", Total="sum").sort_values("Total", ascending=False)
        for _, r in grp.iterrows():
            inc_rows.append({"Source": "Spark Import", "Category": str(r["category"]), "Transactions": int(r["Count"]), "Total ($)": round(float(r["Total"]), 2)})
    if not income_df.empty:
        grp = income_df.groupby("category", as_index=False)["amount"].agg(Count="count", Total="sum").sort_values("Total", ascending=False)
        for _, r in grp.iterrows():
            inc_rows.append({"Source": "Manual Entry", "Category": str(r["category"]), "Transactions": int(r["Count"]), "Total ($)": round(float(r["Total"]), 2)})
    if inc_rows:
        income_summary_df = pd.DataFrame(inc_rows)
        income_summary_df = pd.concat(
            [
                income_summary_df,
                pd.DataFrame(
                    [
                        {
                            "Source": "TOTAL",
                            "Category": "",
                            "Transactions": int(income_summary_df["Transactions"].sum()),
                            "Total ($)": metrics["gross_income"],
                        }
                    ]
                ),
            ],
            ignore_index=True,
        )
    else:
        income_summary_df = pd.DataFrame(columns=["Source", "Category", "Transactions", "Total ($)"])

    # Sheet 4 & 5: All Expenses + Expense Tax Summary
    if not expenses_df.empty:
        exp_sorted = expenses_df.sort_values("date", ascending=True).copy()
        exp_sorted["Deductible ($)"] = [
            calc_deductible_amount(a, p) for a, p in zip(exp_sorted["amount"], exp_sorted["business_pct"])
        ]
        if receipt_name_map is not None:
            receipt_col = [receipt_name_map.get(int(idx), str(r["receipt_filename"])) for idx, r in exp_sorted.iterrows()]
        else:
            receipt_col = exp_sorted["receipt_filename"].tolist()

        all_exp_df = pd.DataFrame(
            {
                "Date": exp_sorted["date"].apply(format_us_date_str),
                "Category": exp_sorted["category"],
                "Vehicle / Other": exp_sorted["category"].apply(lambda c: "Vehicle" if is_vehicle_category(c) else "Non-Vehicle"),
                "Description": exp_sorted["description"],
                "Amount ($)": exp_sorted["amount"].round(2),
                "Business (%)": exp_sorted["business_pct"].astype(int),
                "Deductible ($)": exp_sorted["Deductible ($)"],
                "Receipt File": receipt_col,
            }
        )
        exp_summary_df = (
            all_exp_df.groupby("Category", as_index=False)
            .agg(
                Count=("Amount ($)", "count"),
                Total_Spent=("Amount ($)", "sum"),
                Deductible_Total=("Deductible ($)", "sum"),
            )
            .rename(columns={"Total_Spent": "Total Spent ($)", "Deductible_Total": "Deductible Total ($)"})
            .sort_values("Deductible Total ($)", ascending=False)
        )
        exp_summary_df["Total Spent ($)"] = exp_summary_df["Total Spent ($)"].round(2)
        exp_summary_df["Deductible Total ($)"] = exp_summary_df["Deductible Total ($)"].round(2)
        exp_summary_df = pd.concat(
            [
                exp_summary_df,
                pd.DataFrame(
                    [
                        {
                            "Category": "TOTAL",
                            "Count": int(exp_summary_df["Count"].sum()),
                            "Total Spent ($)": metrics["total_expenses_spent"],
                            "Deductible Total ($)": metrics["total_deductible_expenses"],
                        }
                    ]
                ),
            ],
            ignore_index=True,
        )
    else:
        all_exp_df = pd.DataFrame(
            columns=["Date", "Category", "Vehicle / Other", "Description", "Amount ($)", "Business (%)", "Deductible ($)", "Receipt File"]
        )
        exp_summary_df = pd.DataFrame(columns=["Category", "Count", "Total Spent ($)", "Deductible Total ($)"])

    # Sheet 6: Weekly Mileage
    if not mileage_df.empty:
        sorted_m = mileage_df.sort_values("week_ending", ascending=True).copy()
        sorted_m["IRS Rate ($/mi)"] = sorted_m["week_ending"].apply(get_irs_mileage_rate)
        sorted_m["Est. Deduction ($)"] = [
            calc_mileage_deduction(b, r)
            for b, r in zip(sorted_m["business_miles"], sorted_m["IRS Rate ($/mi)"])
        ]
        mileage_export_df = pd.DataFrame(
            {
                "Week Ending": sorted_m["week_ending"].apply(format_us_date_str),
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

    # Sheet 7: Tax Documents (1099s, W-2s, etc.)
    if not tax_docs_df.empty:
        if tax_doc_name_map is not None:
            td_file_col = [tax_doc_name_map.get(int(idx), str(r["filename"])) for idx, r in tax_docs_df.iterrows()]
        else:
            td_file_col = tax_docs_df["filename"].tolist()
        tax_docs_export_df = pd.DataFrame(
            {
                "Tax Year": tax_docs_df["tax_year"],
                "Document Type": tax_docs_df["doc_type"],
                "Issuer / Employer": tax_docs_df["issuer"],
                "Original Filename": tax_docs_df["original_filename"],
                "Saved File": td_file_col,
                "Notes": tax_docs_df["notes"],
                "Uploaded": tax_docs_df["uploaded_at"].apply(format_us_date_str),
            }
        )
    else:
        tax_docs_export_df = pd.DataFrame(
            columns=["Tax Year", "Document Type", "Issuer / Employer", "Original Filename", "Saved File", "Notes", "Uploaded"]
        )

    # Sheet 8: Bank Statements Index
    if not statements_df.empty:
        stmt_export_df = pd.DataFrame(
            {
                "Period": statements_df["statement_period"].apply(lambda p: format_month_label(p) if p else "—"),
                "Bank / Card": statements_df["account_name"],
                "Original Filename": statements_df["original_filename"],
                "Saved File": statements_df["filename"],
                "Notes": statements_df["notes"],
                "Uploaded": statements_df["uploaded_at"].apply(format_us_date_str),
            }
        )
    else:
        stmt_export_df = pd.DataFrame(
            columns=["Period", "Bank / Card", "Original Filename", "Saved File", "Notes", "Uploaded"]
        )

    output = io.BytesIO()
    sheets = [
        ("Schedule C Summary", sched_df),
        ("Monthly P&L", monthly_df),
        ("Income Summary", income_summary_df),
        ("All Expenses", all_exp_df),
        ("Expense Summary", exp_summary_df),
        ("Weekly Mileage", mileage_export_df),
        ("Tax Documents", tax_docs_export_df),
        ("Bank Statements", stmt_export_df),
    ]

    money_headers = {
        "Amount ($)",
        "Deductible ($)",
        "Total ($)",
        "Total Spent ($)",
        "Deductible Total ($)",
        "Est. Deduction ($)",
        "Gross Income ($)",
        "Total Expenses ($)",
        "Deductible Expenses ($)",
        "Est. Mileage Deduction ($)",
        "Net Profit — Std Mileage ($)",
        "Net Profit — Actual ($)",
    }

    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        for sheet_name, df_sheet in sheets:
            df_sheet.to_excel(writer, sheet_name=sheet_name, index=False)
            ws = writer.sheets[sheet_name]
            for col in ws.columns:
                max_len = max(len(str(cell.value or "")) for cell in col)
                ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 48)

            for row in ws.iter_rows(min_row=2):
                for cell in row:
                    header = ws.cell(row=1, column=cell.column).value
                    if header in money_headers and isinstance(cell.value, (int, float)):
                        cell.number_format = "$#,##0.00"
                    elif header == "IRS Rate ($/mi)" and isinstance(cell.value, (int, float)):
                        cell.number_format = "$#,##0.000"
                    elif header in ("Start Odometer", "End Odometer", "Total Miles") and isinstance(cell.value, (int, float)):
                        cell.number_format = "#,##0"
                    elif header in ("Commute Miles", "Business Miles", "Hours Worked") and isinstance(cell.value, (int, float)):
                        cell.number_format = "#,##0.##"
                    elif sheet_name == "Schedule C Summary" and header == "Amount / Value" and isinstance(cell.value, (int, float)):
                        item_label = str(ws.cell(row=cell.row, column=2).value or "")
                        if any(k in item_label for k in ("Odometer", "Miles")):
                            cell.number_format = "#,##0.##"
                        elif "Hours" in item_label:
                            cell.number_format = "#,##0.##"
                        else:
                            cell.number_format = "$#,##0.00"

    output.seek(0)
    return output, metrics


def build_accountant_packet_zip(year_filter: str = "all") -> tuple[io.BytesIO, str]:
    """Create a complete Accountant Tax Packet (.zip) with Schedule C workbook, neatly named receipts, tax documents, and statements."""
    expenses_df = filter_df_by_year(load_expenses(), "date", year_filter)
    statements_df = filter_statements_by_year(load_statements(), year_filter)
    tax_docs_df = filter_tax_docs_by_year(load_tax_documents(), year_filter)

    year_tag = year_filter if (year_filter and year_filter != "all") else "AllYears"
    used_names: set[str] = set()
    receipt_map: dict[int, str] = {}
    receipt_files_to_pack: list[tuple[str, str]] = []

    if not expenses_df.empty:
        for idx, row in expenses_df.iterrows():
            raw_fn = str(row.get("receipt_filename", "")).strip()
            if not raw_fn:
                continue
            src_path = os.path.join(RECEIPTS_DIR, os.path.basename(raw_fn))
            if os.path.isfile(src_path):
                clean_name = _safe_packet_receipt_name(row, used_names)
                receipt_map[int(idx)] = clean_name
                receipt_files_to_pack.append((src_path, clean_name))

    used_td_names: set[str] = set()
    tax_doc_map: dict[int, str] = {}
    tax_doc_files_to_pack: list[tuple[str, str]] = []
    if not tax_docs_df.empty:
        for idx, row in tax_docs_df.iterrows():
            raw_fn = str(row.get("filename", "")).strip()
            if not raw_fn:
                continue
            src_path = os.path.join(TAX_DOCS_DIR, os.path.basename(raw_fn))
            if os.path.isfile(src_path):
                clean_name = _safe_packet_tax_doc_name(row, used_td_names)
                tax_doc_map[int(idx)] = clean_name
                tax_doc_files_to_pack.append((src_path, clean_name))

    excel_buf, metrics = build_tax_excel_bytes(
        year_filter=year_filter,
        receipt_name_map=receipt_map,
        tax_doc_name_map=tax_doc_map,
    )
    excel_name = f"BeMyOwnBoss_Tax_Summary_{year_tag}.xlsx"

    stmt_files_to_pack: list[tuple[str, str]] = []
    if not statements_df.empty:
        for _, row in statements_df.iterrows():
            fn = str(row.get("filename", "")).strip()
            if not fn:
                continue
            src_path = os.path.join(STATEMENTS_DIR, os.path.basename(fn))
            if os.path.isfile(src_path):
                stmt_files_to_pack.append((src_path, os.path.basename(fn)))

    readme_text = (
        f"Be My Own Boss — Accountant Tax Packet ({year_tag})\n"
        f"Generated: {datetime.now().strftime('%m/%d/%Y %I:%M %p')}\n"
        f"{'=' * 56}\n\n"
        f"Contents:\n"
        f"  1. {excel_name}\n"
        f"     - Schedule C Summary (Gross Income, Standard Mileage vs. Actual Expenses, Part IV Vehicle Info)\n"
        f"     - Monthly P&L\n"
        f"     - Income Summary\n"
        f"     - All Expenses (with Business % & Deductible amounts)\n"
        f"     - Expense Summary by Category\n"
        f"     - Weekly Mileage Log\n"
        f"     - Tax Documents Index (1099s, W-2s, etc.)\n"
        f"     - Bank Statements Index\n"
        f"  2. tax_documents/ ({len(tax_doc_files_to_pack)} tax form(s): 1099s, W-2s, etc.)\n"
        f"  3. receipts/      ({len(receipt_files_to_pack)} receipt file(s), named YYYY-MM-DD_Category_Merchant_Amount)\n"
        f"  4. statements/    ({len(stmt_files_to_pack)} bank/card statement file(s))\n\n"
        f"Quick Totals ({year_tag}):\n"
        f"  - Gross Income:                 ${metrics['gross_income']:,.2f}\n"
        f"  - Qualified Customer Tips:      ${metrics['qualified_tips_total']:,.2f} (for 2025–2028 federal tip deduction review; SE tax still applies)\n"
        f"  - Business Miles:               {metrics['total_business_miles']:,.2f} mi (of {metrics['total_miles']:,} total mi)\n"
        f"  - Est. IRS Mileage Deduction:   ${metrics['est_mileage_deduction']:,.2f}\n"
        f"  - Actual Vehicle Expenses:      ${metrics['vehicle_deductible_expenses']:,.2f}\n"
        f"  - Non-Vehicle Business Exp.:    ${metrics['non_vehicle_deductible_expenses']:,.2f}\n"
        f"  - Higher Vehicle Deduction:     {metrics['recommended_vehicle_method']}\n"
        f"  - Est. Net Profit (Std Mi):     ${metrics['net_std_mileage']:,.2f}\n"
        f"  - Est. Net Profit (Actual):     ${metrics['net_actual']:,.2f}\n"
    )

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("README_FOR_ACCOUNTANT.txt", readme_text.encode("utf-8"))
        zf.writestr(excel_name, excel_buf.getvalue())
        for src_path, clean_name in tax_doc_files_to_pack:
            zf.write(src_path, arcname=os.path.join("tax_documents", clean_name))
        for src_path, clean_name in receipt_files_to_pack:
            zf.write(src_path, arcname=os.path.join("receipts", clean_name))
        for src_path, stmt_name in stmt_files_to_pack:
            zf.write(src_path, arcname=os.path.join("statements", stmt_name))

    zip_buf.seek(0)
    stamp = datetime.now().strftime("%Y-%m-%d")
    return zip_buf, f"BeMyOwnBoss_Accountant_Packet_{year_tag}_{stamp}.zip"
