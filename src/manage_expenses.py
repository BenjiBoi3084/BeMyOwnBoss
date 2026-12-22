import os
import sys
from datetime import datetime
import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.config import DATA_DIR, EXPENSE_CATEGORIES, EXPENSES_CSV

def add_expense(category, description, amount, receipt_filename=None):
    """
    Adds a new expense record to the expense log.
    """
    if category not in EXPENSE_CATEGORIES:
        EXPENSE_CATEGORIES.append(category)
    
    expense = {
        "date": datetime.now().strftime("%Y-%m-%d"),
        "category": category,
        "description": description,
        "amount": amount,
        "receipt_filename": receipt_filename
    }
    
    # Load existing expenses
    os.makedirs(DATA_DIR, exist_ok=True)
    csv_path = EXPENSES_CSV
    
    if os.path.exists(csv_path):
        df = pd.read_csv(csv_path)
        df = pd.concat([df, pd.DataFrame([expense])], ignore_index=True)
    else:
        df = pd.DataFrame([expense])
    
    df.to_csv(csv_path, index=False)
    print(f"Expense added: {category} - {description} (${amount})")

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Add a business expense to the log.")
    parser.add_argument("--category", required=True, help="Expense category (e.g., Fuel, Maintenance)")
    parser.add_argument("--description", required=True, help="Short description of the expense")
    parser.add_argument("--amount", required=True, type=float, help="Amount of the expense")
    parser.add_argument("--receipt", help="Filename of the receipt (optional)")
    
    args = parser.parse_args()
    add_expense(args.category, args.description, args.amount, args.receipt)
