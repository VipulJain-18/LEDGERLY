# Ledgerly — Phase 1 Architecture & Database Design

**Project:** Ledgerly — Private Personal Finance Management & Decision-Support  
**Phase:** 1 — Technology confirmation, database schema, and project structure  
**Currency:** INR (₹)  
**Architecture:** Python + Flask + SQLite; server-rendered HTML/CSS only

---

## 1. Confirmed technology stack

| Layer | Technology | Purpose |
|---|---|---|
| Language | Python 3.12+ | Business logic and financial calculations |
| Web framework | Flask | Routes, request handling, server-side rendering |
| Templates | Jinja2 | HTML rendering |
| Frontend | HTML5 + CSS3 | Interface and styling; no JavaScript |
| Database | SQLite 3 | Embedded relational database stored in a persistent file |
| DB access | SQLAlchemy 2.x | Database models, parameterized queries, and transactions |
| Charts | Matplotlib | Server-generated PNG charts |
| Data import/export | Python `csv`, `openpyxl` | CSV and Excel import; CSV export |
| Forms/validation | WTForms / server-side validators | Input validation and CSRF protection |
| Deployment | Gunicorn + persistent disk | Production WSGI server and durable database storage |

### Explicit exclusions

- No JavaScript, TypeScript, Node.js, React, Next.js, or client-side chart library.
- No MySQL, PostgreSQL, Supabase, Cloudflare D1, or separate database server.
- No public registration or multi-user features.
- No external financial-data integrations are assumed in the initial build.

### No-JavaScript interaction model

All interactions will be implemented through ordinary HTML forms and Flask routes:
- Add/edit/delete actions submit forms to Flask.
- Search and filters submit GET forms and reload the page.
- Pagination uses normal links.
- CSV/Excel imports use multipart form submissions.
- Charts are generated on the server and displayed as image files.
- Future projections are recalculated on form submission.

This means the application remains usable without JavaScript. Some interactions will involve a page refresh rather than instant client-side updates.

---

## 2. Access gate and privacy scope

The requested initial access rule is a basic credential comparison:

- User ID: `Admin`
- Password: `Admin`

This is **not secure authentication** and is not suitable for a publicly accessible production deployment. It is a convenience gate only. Anyone who can inspect the application source or discover the credentials could gain access.

Implementation requirements for the later security phase:
1. Keep the initial values configurable through environment variables rather than scattering credentials through source files.
2. Do not store credentials in the database or commit production secrets to Git.
3. Use Flask signed sessions with a strong secret key, secure cookie settings, CSRF protection, and server-side route checks.
4. Disable registration completely.
5. Do not deploy with the default `Admin` / `Admin` credentials or expose the site publicly while they remain active.
6. Use HTTPS in deployment.

The requested scope is a single fixed administrator login gate, not user registration, roles, password recovery, or multi-user identity management. A login gate remains a minimal access-control mechanism.

---

## 3. Financial data accuracy rules

### 3.1 Currency

All rupee amounts are stored as integer paise in SQLite `INTEGER` columns.

- ₹1.00 = 100 paise
- ₹1,234.56 = 123456 paise
- Convert user input from decimal text using Python `Decimal`, never `float`.
- Format paise back to rupees only for display.
- Validate positive transaction amounts and enforce transaction-specific rules in the service layer.

Example:

```python
from decimal import Decimal

def rupees_to_paise(value: str) -> int:
    amount = Decimal(value).quantize(Decimal("0.01"))
    if amount <= 0:
        raise ValueError("Amount must be greater than zero.")
    return int(amount * 100)

def paise_to_rupees(value: int) -> str:
    return f"{(Decimal(value) / Decimal(100)):.2f}"
```

### 3.2 Account balance

For each account:

`Current balance = Opening balance + income - expenses - transfers out + transfers in - investment outflows + investment inflows`

The implementation must avoid counting a transfer twice in consolidated cash flow. Transfers change account balances but are not income or expense.

Investment purchases are transfers from a cash/bank account into an investment asset, not household consumption expenses. Investment sale proceeds and redemptions must also be classified separately from income unless the user explicitly records realized gains as income.

### 3.3 Net worth

`Net Worth = Total liquid account balances + Current investment values + Other tracked assets - Tracked liabilities`

The application will track liabilities as accounts with account type `LIABILITY`. Net worth must subtract their outstanding balance.

### 3.4 Savings rate

`Savings Rate (%) = (Income - Expenses) / Income × 100`

If income is zero for a period, display “—” rather than divide by zero. Transfers and investment purchases are excluded from expenses for this metric.

### 3.5 Projection

A basic projection can use average monthly surplus:

`Future corpus = Current investable corpus + (Monthly surplus × Number of months)`

An optional assumed annual return can be applied using a monthly compounding formula. The UI must label the result as an estimate, not a guaranteed return. Inputs, assumptions, and projection period must be visible.

---

## 4. SQLite database schema

The complete SQLite DDL is in [`database/schema.sql`](database/schema.sql). It is written for SQLite 3 and can be initialized with Python's built-in `sqlite3` module or SQLAlchemy.

### 4.1 Tables and responsibilities

| Table | Purpose |
|---|---|
| `accounts` | Bank accounts, wallets, cash, investment accounts, and liabilities |
| `categories` | Income and expense categories with optional parent category |
| `investment_assets` | Individual mutual funds, equities, FDs, and other tracked holdings |
| `transactions` | Main financial ledger for income, expenses, transfers, and investment movements |
| `investment_transactions` | Units, unit price, and asset-level investment activity linked to ledger entries |
| `valuation_snapshots` | Historical market/current valuations for investment assets |
| `import_batches` | Audit record of each CSV/Excel import |
| `app_settings` | Single-installation preferences and dashboard assumptions |

### 4.2 Transaction design

`transactions.transaction_type` supports:
- `INCOME`
- `EXPENSE`
- `TRANSFER`
- `INVESTMENT`

Important rules:
- Every transaction has a source account.
- A transfer has a destination account and must not have the same source and destination.
- Income and expense transactions do not require a destination account.
- Investment transactions can link to an investment asset through `investment_transactions`.
- Amounts are stored in integer paise.
- `is_recurring` records whether the transaction is recurring; automatic scheduling can be added separately.
- `import_fingerprint` supports duplicate detection for imported rows. It is nullable so manually entered transactions are not forced into a global uniqueness rule.
- The application will require confirmation before deleting a transaction.

### 4.3 Duplicate import detection

For imported records, the application will normalize:
- date,
- amount in paise,
- transaction type,
- account,
- description/notes,
- category.

It will compute a SHA-256 fingerprint. Before inserting a row, it will check whether the same fingerprint already exists. The unique constraint on non-null fingerprints provides a final guard against repeated imports.

A fingerprint is a practical duplicate heuristic, not proof that two real-world transactions are identical. The import screen must allow the user to review potential duplicates before import.

---

## 5. SQLite operational configuration

SQLite is appropriate for a private, primarily single-user Ledgerly deployment. It supports the required relational tables, constraints, indexes, atomic transactions, and integer-paise storage.

Recommended connection settings for the application:
- Enable foreign-key enforcement on every database connection using `PRAGMA foreign_keys = ON`.
- Enable Write-Ahead Logging using `PRAGMA journal_mode = WAL`.
- Set a reasonable busy timeout, such as `PRAGMA busy_timeout = 5000`.
- Use a persistent local disk for the database file.
- Keep the database outside publicly served static directories.
- Back up using SQLite's online backup API or the SQLite backup command; do not casually copy a live database file while writes are in progress.
- Test restore procedures and run `PRAGMA integrity_check` periodically.

SQLite allows multiple readers but serializes writes: only one write transaction can be active at a time. This is normally acceptable for one user. If the application later needs many concurrent users or frequent simultaneous writes, migrate to PostgreSQL or MySQL.

**Deployment warning:** Do not store the live `.db` file on an ephemeral filesystem or an unreliable network share. The hosting provider must offer persistent disk storage and a backup plan.

---

## 6. Project directory structure

```text
ledgerly/
├── app/
│   ├── __init__.py
│   ├── config.py
│   ├── extensions.py
│   ├── models/
│   │   ├── __init__.py
│   │   ├── account.py
│   │   ├── category.py
│   │   ├── transaction.py
│   │   ├── investment.py
│   │   └── import_batch.py
│   ├── routes/
│   │   ├── login.py
│   │   ├── dashboard.py
│   │   ├── accounts.py
│   │   ├── transactions.py
│   │   ├── investments.py
│   │   ├── imports.py
│   │   └── exports.py
│   ├── services/
│   │   ├── money.py
│   │   ├── ledger.py
│   │   ├── balances.py
│   │   ├── analytics.py
│   │   ├── projections.py
│   │   ├── imports.py
│   │   └── exports.py
│   ├── templates/
│   │   ├── base.html
│   │   ├── login.html
│   │   ├── dashboard.html
│   │   ├── accounts/
│   │   ├── transactions/
│   │   ├── investments/
│   │   └── imports/
│   └── static/
│       ├── css/
│       │   ├── style.css
│       │   └── components.css
│       ├── images/
│       └── charts/
├── database/
│   └── schema.sql
├── instance/
│   └── ledgerly.db
├── tests/
│   ├── test_money.py
│   ├── test_ledger.py
│   ├── test_balances.py
│   ├── test_imports.py
│   └── test_analytics.py
├── .env.example
├── .gitignore
├── requirements.txt
├── run.py
└── README.md
```

The structure separates routes, database models, business rules, templates, and static assets. Financial calculations belong in `services/`, not directly inside route functions. The SQLite database will live in Flask's `instance/` directory, which must not be publicly served or committed to source control.

---

## 7. Functional coverage plan

| Feature | Planned implementation |
|---|---|
| Basic Admin login gate | Flask session and protected route decorator |
| Multiple accounts | Account CRUD and account-type filters |
| Liquid balance | Opening balance plus ledger movements |
| Investment value | Investment assets and valuation snapshots |
| Net worth | Consolidated assets less liabilities |
| Transaction CRUD | Server-rendered forms and validated Flask routes |
| Categories/sub-categories | Self-referencing category table |
| Search and filters | GET parameters for dates, type, account, category |
| CSV/Excel import | `csv` and `openpyxl`, duplicate review |
| CSV export | Export filtered query or complete ledger |
| Monthly cash flow | Group ledger records by month |
| Expense breakdown | Category aggregation and Matplotlib chart |
| Savings rate | Monthly income and expense calculation |
| Asset allocation | Current asset valuation grouped by asset class |
| Runway/projection | Average surplus and configurable assumptions |
| Responsive layout | CSS media queries; no JavaScript required |

---

## 8. Visual design system

No pink shades will be used.

| Token | Hex | Use |
|---|---|---|
| Deep Navy | `#14213D` | Sidebar, headings, navigation |
| Slate | `#263449` | Secondary surfaces |
| Emerald | `#168B68` | Positive balances, income, savings |
| Teal | `#20A4A6` | Charts and secondary highlights |
| Amber | `#E6A23C` | Warnings and pending items |
| Red | `#D9534F` | Expenses, destructive actions |
| Off White | `#F5F7FA` | Main page background |
| White | `#FFFFFF` | Cards and forms |
| Muted Grey | `#667085` | Secondary text and labels |

Design principles:
- Clean financial dashboard aesthetic.
- Navy navigation with a light content canvas.
- Green for positive cash flow; red for expenses and negative values.
- Consistent spacing, readable tables, clear empty states, and visible form validation.
- Responsive desktop/tablet/mobile layouts using CSS only.
- Charts use a consistent non-pink palette.

---

## 9. Phase-by-phase delivery plan

### Phase 1 — Architecture and schema
- Confirm stack.
- Finalize SQLite schema.
- Define application structure and visual system.
- **Deliverables:** this document and `database/schema.sql`.

### Phase 2 — Basic access gate and application foundation
- Flask app factory and configuration.
- Basic `Admin` / `Admin` credential comparison, configurable through environment variables.
- Session handling, route protection, CSRF protection, and safe cookie configuration.
- Base layout and responsive navigation.

### Phase 3 — Accounts and ledger
- Account creation and editing.
- Transaction create/read/update/delete.
- Category management.
- Transfer and investment transaction rules.
- CSV/Excel import with duplicate review.
- Filtered and full CSV export.

### Phase 4 — Decision-support dashboard
- Net worth and account summaries.
- Monthly income, expense, surplus, and savings rate.
- Category-wise spending charts and tables.
- Asset allocation and investment valuation.
- Runway and future corpus projection with explicit assumptions.

### Phase 5 — Deployment
- Persistent storage provisioning and SQLite initialization.
- Environment variables and secret management.
- Gunicorn deployment behind HTTPS.
- Backups, error logging, and production checks.
- Verify the default credentials have been changed before public exposure.

**Each phase will be delivered separately. Work on the next phase should begin only after the user confirms the current phase.**

---

## 10. Phase 1 acceptance checklist

- [x] Python + Flask selected.
- [x] SQLite selected.
- [x] JavaScript excluded.
- [x] INR amounts stored as integer paise.
- [x] Single-administrator scope documented.
- [x] Requested initial credential values documented with security warning.
- [x] Accounts, categories, transactions, investments, valuations, and import tables designed.
- [x] CSV/Excel import and CSV export accounted for.
- [x] Analytics and projection data requirements accounted for.
- [x] Non-pink color palette defined.
- [x] Project folder structure defined.
- [x] SQLite WAL, foreign-key, timeout, backup, and persistent-storage guidance included.

---

## 11. Before implementation

The schema is designed for the stated feature set. During implementation, validation, transaction atomicity, and tests will be added alongside each feature rather than leaving incomplete placeholder code.

**Phase 1 is ready for review.** Confirm this architecture to proceed to Phase 2.
