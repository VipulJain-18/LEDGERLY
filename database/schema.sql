-- Ledgerly Multi-User SQLite schema
-- Compatible with SQLite 3.35+.
-- All monetary values are stored as integer paise.
-- Database file example: instance/ledgerly.db

PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL UNIQUE CHECK (length(trim(user_id)) >= 3),
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0 CHECK (is_admin IN (0, 1)),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_users_user_id_lower
ON users(lower(user_id));

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    account_type TEXT NOT NULL CHECK (account_type IN (
        'SAVINGS', 'CURRENT', 'WALLET', 'CASH',
        'MUTUAL_FUND', 'EQUITY', 'FIXED_DEPOSIT',
        'OTHER_INVESTMENT', 'LIABILITY'
    )),
    institution TEXT,
    account_number_last4 TEXT CHECK (
        account_number_last4 IS NULL OR length(account_number_last4) = 4
    ),
    currency TEXT NOT NULL DEFAULT 'INR' CHECK (currency = 'INR'),
    opening_balance_paise INTEGER NOT NULL DEFAULT 0,
    opening_balance_date TEXT NOT NULL, -- ISO date: YYYY-MM-DD
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_accounts_user
ON accounts(user_id, is_active);

CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    category_type TEXT NOT NULL CHECK (category_type IN ('INCOME', 'EXPENSE')),
    parent_id INTEGER,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    FOREIGN KEY (parent_id) REFERENCES categories(id)
        ON UPDATE CASCADE ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_category_sibling
ON categories(user_id, name, category_type, ifnull(parent_id, 0));

CREATE INDEX IF NOT EXISTS idx_categories_type_active
ON categories(user_id, category_type, is_active);

CREATE TABLE IF NOT EXISTS investment_assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    asset_class TEXT NOT NULL CHECK (asset_class IN (
        'MUTUAL_FUND', 'EQUITY', 'FIXED_DEPOSIT',
        'BOND', 'GOLD', 'OTHER'
    )),
    symbol_or_identifier TEXT,
    investment_account_id INTEGER,
    units TEXT NOT NULL DEFAULT '0', -- Decimal string; parsed with Python Decimal
    average_cost_paise INTEGER NOT NULL DEFAULT 0 CHECK (average_cost_paise >= 0),
    current_value_paise INTEGER NOT NULL DEFAULT 0 CHECK (current_value_paise >= 0),
    valuation_date TEXT,
    maturity_date TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    FOREIGN KEY (investment_account_id) REFERENCES accounts(id)
        ON UPDATE CASCADE ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_assets_class_active
ON investment_assets(user_id, asset_class, is_active);

CREATE INDEX IF NOT EXISTS idx_assets_valuation_date
ON investment_assets(user_id, valuation_date);

CREATE TABLE IF NOT EXISTS import_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    source_filename TEXT NOT NULL,
    source_format TEXT NOT NULL CHECK (source_format IN ('CSV', 'XLSX')),
    rows_seen INTEGER NOT NULL DEFAULT 0 CHECK (rows_seen >= 0),
    rows_imported INTEGER NOT NULL DEFAULT 0 CHECK (rows_imported >= 0),
    rows_skipped INTEGER NOT NULL DEFAULT 0 CHECK (rows_skipped >= 0),
    rows_flagged_duplicate INTEGER NOT NULL DEFAULT 0 CHECK (rows_flagged_duplicate >= 0),
    status TEXT NOT NULL DEFAULT 'STARTED'
        CHECK (status IN ('STARTED', 'COMPLETED', 'FAILED')),
    error_summary TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT,
    FOREIGN KEY (user_id) REFERENCES users(id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_import_batches_created
ON import_batches(user_id, created_at);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    transaction_date TEXT NOT NULL, -- ISO date: YYYY-MM-DD
    transaction_type TEXT NOT NULL CHECK (
        transaction_type IN ('INCOME', 'EXPENSE', 'TRANSFER', 'INVESTMENT')
    ),
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    category_id INTEGER,
    account_id INTEGER NOT NULL,
    destination_account_id INTEGER,
    payment_mode TEXT NOT NULL DEFAULT 'OTHER' CHECK (payment_mode IN (
        'CASH', 'UPI', 'CARD', 'NET_BANKING',
        'BANK_TRANSFER', 'CHEQUE', 'AUTO_DEBIT', 'OTHER'
    )),
    description TEXT,
    sub_category_text TEXT,
    is_recurring INTEGER NOT NULL DEFAULT 0 CHECK (is_recurring IN (0, 1)),
    notes TEXT,
    import_batch_id INTEGER,
    import_fingerprint TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (
        (transaction_type = 'TRANSFER'
            AND destination_account_id IS NOT NULL
            AND destination_account_id <> account_id)
        OR
        (transaction_type <> 'TRANSFER'
            AND destination_account_id IS NULL)
    ),
    FOREIGN KEY (user_id) REFERENCES users(id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    FOREIGN KEY (category_id) REFERENCES categories(id)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    FOREIGN KEY (account_id) REFERENCES accounts(id)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    FOREIGN KEY (destination_account_id) REFERENCES accounts(id)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    FOREIGN KEY (import_batch_id) REFERENCES import_batches(id)
        ON UPDATE CASCADE ON DELETE SET NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_transactions_user_fingerprint
ON transactions(user_id, import_fingerprint)
WHERE import_fingerprint IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_transactions_date
ON transactions(user_id, transaction_date);

CREATE INDEX IF NOT EXISTS idx_transactions_type_date
ON transactions(user_id, transaction_type, transaction_date);

CREATE INDEX IF NOT EXISTS idx_transactions_account_date
ON transactions(user_id, account_id, transaction_date);

CREATE INDEX IF NOT EXISTS idx_transactions_category_date
ON transactions(user_id, category_id, transaction_date);

CREATE INDEX IF NOT EXISTS idx_transactions_description
ON transactions(description);

CREATE TABLE IF NOT EXISTS investment_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id INTEGER NOT NULL UNIQUE,
    investment_asset_id INTEGER NOT NULL,
    activity_type TEXT NOT NULL CHECK (activity_type IN (
        'BUY', 'SELL', 'DIVIDEND', 'INTEREST',
        'MATURITY', 'SPLIT', 'BONUS', 'OTHER'
    )),
    units TEXT NOT NULL DEFAULT '0', -- Decimal string; parsed with Python Decimal
    unit_price_paise INTEGER NOT NULL DEFAULT 0 CHECK (unit_price_paise >= 0),
    charges_paise INTEGER NOT NULL DEFAULT 0 CHECK (charges_paise >= 0),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (transaction_id) REFERENCES transactions(id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    FOREIGN KEY (investment_asset_id) REFERENCES investment_assets(id)
        ON UPDATE CASCADE ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_investment_activity
ON investment_transactions(activity_type);

CREATE TABLE IF NOT EXISTS valuation_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    investment_asset_id INTEGER NOT NULL,
    valuation_date TEXT NOT NULL, -- ISO date: YYYY-MM-DD
    units TEXT NOT NULL DEFAULT '0',
    value_paise INTEGER NOT NULL CHECK (value_paise >= 0),
    source TEXT,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (investment_asset_id, valuation_date),
    FOREIGN KEY (investment_asset_id) REFERENCES investment_assets(id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_valuation_date
ON valuation_snapshots(valuation_date);

CREATE TABLE IF NOT EXISTS app_settings (
    user_id INTEGER NOT NULL,
    setting_key TEXT NOT NULL,
    setting_value TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, setting_key),
    FOREIGN KEY (user_id) REFERENCES users(id)
        ON UPDATE CASCADE ON DELETE CASCADE
);
