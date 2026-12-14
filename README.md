# Ledgerly — Private Personal Finance Management & Decision-Support

**Ledgerly** is a single-administrator, INR-first (`₹`) personal finance and decision-support web application built with **Python, Flask, Jinja2, HTML5/CSS3 (zero JavaScript), SQLite 3 (WAL mode), SQLAlchemy 2.x, Matplotlib, and openpyxl**.

## Features

- **Single-Administrator Access Gate**: Configurable via `ADMIN_USER_ID` and `ADMIN_PASSWORD` environment variables (defaults to `Admin` / `Admin` for local convenience — **change before any public deployment**), protected by signed Flask sessions, `HttpOnly` / `SameSite=Lax` cookies, and global CSRF protection.
- **Exact Integer-Paise Accounting**: All monetary values are parsed via `Decimal` and stored as integer paise (`₹1.00 = 100 paise`) in SQLite `INTEGER` columns, formatted in Indian numbering (`₹1,23,456.78`).
- **Multi-Account & Net Worth Tracking**: Supports `SAVINGS`, `CURRENT`, `WALLET`, `CASH`, `MUTUAL_FUND`, `EQUITY`, `FIXED_DEPOSIT`, `OTHER_INVESTMENT`, and `LIABILITY` accounts.
- **Strict Cash Flow Classification**: `TRANSFER` and `INVESTMENT` transactions adjust balances without inflating household income or expenses.
- **Categories & Subcategories**: Hierarchical `INCOME` and `EXPENSE` categories.
- **Confirmed Deletion & Zero JavaScript**: All forms, filters, pagination, duplicate review, and delete confirmations work via standard HTML forms and Flask routes.
- **CSV & Excel (`.xlsx`) Import with Duplicate Review**: Computes normalized SHA-256 fingerprints (`import_fingerprint`) and lets you inspect and override or skip potential duplicates before committing an `ImportBatch`.
- **Filtered & Full CSV Export**: Export any filtered ledger view or the complete ledger.
- **Decision-Support Dashboard**: Net worth, liquid balance, liabilities, period income/expense/surplus, savings rate (`—` when income is zero), emergency runway, asset allocation, server-generated Matplotlib PNG charts (non-pink palette), and configurable future corpus projections.

## Local Setup (Windows PowerShell)

```powershell
# 1. Create and activate virtual environment (already created in .venv if built locally)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure environment
Copy-Item .env.example .env
# Edit .env and set a strong SECRET_KEY plus custom ADMIN_USER_ID / ADMIN_PASSWORD

# 4. Run the application
python run.py
```

Open `http://127.0.0.1:5000` in your browser.

## Production Deployment (Linux + Gunicorn)

1. Provision persistent disk storage for `instance/ledgerly.db`.
2. Set `FLASK_ENV=production`, a strong `SECRET_KEY`, `SESSION_COOKIE_SECURE=true`, and non-default `ADMIN_USER_ID` / `ADMIN_PASSWORD`.
3. Serve behind HTTPS reverse proxy (Nginx/Caddy):

```bash
gunicorn -w 2 -b 127.0.0.1:8000 run:app
```

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
