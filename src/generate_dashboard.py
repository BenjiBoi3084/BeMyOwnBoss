from __future__ import annotations

import glob
import os
import sys
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

# Allow running directly (`python src/generate_dashboard.py`) or as a module (`python -m src.generate_dashboard`)
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.config import DATA_DIR, DASHBOARD_FILE


def format_currency(value: float) -> str:
    return f"-${abs(value):,.2f}" if value < 0 else f"${value:,.2f}"


def find_latest_earnings_file(search_dir: str | None = None) -> str:
    """Return the most recently modified Spark earnings export in Downloads (or search_dir)."""
    folder = search_dir or os.path.join(os.path.expanduser("~"), "Downloads")
    pattern = os.path.join(folder, "earnings_export*.xlsx")
    matches = glob.glob(pattern)
    if not matches:
        raise FileNotFoundError(
            f"No earnings export matching 'earnings_export*.xlsx' found in {folder}"
        )
    return max(matches, key=os.path.getmtime)


def load_earnings(file_path: str | None = None) -> pd.DataFrame:
    path = file_path or find_latest_earnings_file()

    # Peek at the first 25 rows without a header to locate the row containing 'Trip ID'
    preview = pd.read_excel(path, sheet_name="Transactions", header=None, nrows=25)
    header_row_index = None
    for i, row in preview.iterrows():
        if any(str(val).strip() == "Trip ID" for val in row.values):
            header_row_index = i
            break

    # Read the full sheet (no nrows cap) starting at the detected header row
    if header_row_index is not None:
        df = pd.read_excel(path, sheet_name="Transactions", header=header_row_index)
    else:
        df = pd.read_excel(path, sheet_name="Transactions", header=5)

    df.columns = [
        str(col).strip() if pd.notna(col) else f"Unnamed_{i}"
        for i, col in enumerate(df.columns)
    ]

    if "Deposited" in df.columns:
        df["Deposited"] = pd.to_numeric(df["Deposited"], errors="coerce")
        df = df.dropna(subset=["Deposited"]).reset_index(drop=True)
    else:
        df["Deposited"] = pd.Series(dtype="float64")

    return df


def load_expenses() -> pd.DataFrame:
    csv_path = os.path.join(DATA_DIR, "expenses.csv")
    if os.path.exists(csv_path):
        df = pd.read_csv(csv_path)
        if "amount" in df.columns:
            df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
        return df
    return pd.DataFrame(
        columns=["date", "category", "description", "amount", "receipt_filename"]
    )


def generate_dashboard(earnings_path: str | None = None) -> None:
    earnings_df = load_earnings(earnings_path)
    expenses_df = load_expenses()

    total_earnings = float(earnings_df["Deposited"].sum()) if not earnings_df.empty else 0.0
    total_expenses = float(expenses_df["amount"].sum()) if not expenses_df.empty else 0.0
    net_profit = total_earnings - total_expenses

    # 1. Expenses by Category
    if not expenses_df.empty:
        category_totals = (
            expenses_df.groupby("category", as_index=False)["amount"].sum()
        )
        fig_cat = px.bar(
            category_totals,
            x="category",
            y="amount",
            title="Expenses by Category",
            labels={"amount": "Amount ($)", "category": "Category"},
            color="category",
        )
        cat_html = fig_cat.to_html(full_html=False, include_plotlyjs="cdn")
    else:
        cat_html = "<p>No expenses logged yet.</p>"

    # 2. Net Profit Gauge
    fig_profit = go.Figure(
        go.Indicator(
            mode="gauge+number",
            value=net_profit,
            number={"prefix": "$", "valueformat": ",.2f"},
            title={"text": "Net Profit"},
            gauge={
                "axis": {"range": [min(0, net_profit), max(total_earnings, 1000)]},
                "bar": {"color": "darkblue"},
                "steps": [{"range": [0, max(total_earnings, 0)], "color": "lightgray"}],
            },
        )
    )
    profit_html = fig_profit.to_html(
        full_html=False,
        include_plotlyjs="cdn" if expenses_df.empty else False,
    )

    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <title>Be My Own Boss - Dashboard</title>
    <style>
        body {{ font-family: sans-serif; background: #f4f4f9; padding: 20px; }}
        .card {{ background: white; border-radius: 10px; padding: 20px; box-shadow: 0 4px 6px rgba(0,0,0,0.1); margin-bottom: 20px; }}
        h1 {{ color: #333; }}
    </style>
</head>
<body>
    <h1>Be My Own Boss Dashboard</h1>
    <div class="card">
        <p>Total Earnings: {format_currency(total_earnings)}</p>
        <p>Total Expenses: {format_currency(total_expenses)}</p>
        <p><strong style="font-size: 1.5em;">Net Profit: {format_currency(net_profit)}</strong></p>
    </div>
    <div class="card">
        {cat_html}
    </div>
    <div class="card">
        {profit_html}
    </div>
</body>
</html>
"""

    with open(DASHBOARD_FILE, "w", encoding="utf-8") as f:
        f.write(html_content)
    print(f"Dashboard generated at {DASHBOARD_FILE}")


if __name__ == "__main__":
    generate_dashboard()
