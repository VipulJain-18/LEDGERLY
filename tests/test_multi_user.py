"""Tests for multi-user registration, authentication, isolation, admin console, and legacy migration."""

from __future__ import annotations

import io
import re
import sqlite3

from sqlalchemy import text

from app import create_app
from app.config import TestConfig
from app.services.imports import build_import_preview, commit_import_preview


def test_user_registration_login_and_complete_data_isolation(app, client):
    # 1. Admin logs in and creates data
    resp = client.post(
        "/login",
        data={"user_id": "Admin", "password": "Admin"},
        follow_redirects=True,
    )
    assert resp.status_code == 200

    client.post(
        "/accounts/new",
        data={
            "name": "Shared Bank Name",
            "account_type": "SAVINGS",
            "opening_balance": "25000.00",
            "opening_balance_date": "2026-04-01",
            "is_active": "1",
        },
        follow_redirects=True,
    )
    client.post(
        "/transactions/new",
        data={
            "transaction_date": "2026-04-05",
            "transaction_type": "INCOME",
            "amount": "80000.00",
            "account_id": "1",
            "payment_mode": "BANK_TRANSFER",
            "description": "Admin Secret Salary",
        },
        follow_redirects=True,
    )
    client.post(
        "/investments/new",
        data={
            "name": "Admin Nifty Holding",
            "asset_class": "MUTUAL_FUND",
            "units": "10",
            "average_cost": "1000.00",
            "current_value": "12000.00",
            "valuation_date": "2026-04-05",
            "is_active": "1",
        },
        follow_redirects=True,
    )
    client.post(
        "/classifications/rules/add",
        data={
            "keyword": "ADMINONLYKEY",
            "category_name": "Salary",
            "sub_category": "Admin Pay",
        },
        follow_redirects=True,
    )
    client.post("/logout", follow_redirects=True)

    # 2. Register a second user via /register with a different User ID
    reg_page = client.get("/register")
    assert reg_page.status_code == 200
    assert b"Create Account" in reg_page.data

    reg_resp = client.post(
        "/register",
        data={
            "user_id": "alice_user",
            "display_name": "Alice",
            "password": "AlicePass123",
            "confirm_password": "AlicePass123",
        },
        follow_redirects=True,
    )
    assert reg_resp.status_code == 200
    assert b"Welcome, Alice!" in reg_resp.data
    assert b"Admin Secret Salary" not in reg_resp.data
    assert b"Shared Bank Name" not in reg_resp.data

    # Default categories were seeded for Alice, and she has zero accounts/transactions/assets
    assert client.get("/accounts").data.find(b"Shared Bank Name") == -1
    assert client.get("/transactions").data.find(b"Admin Secret Salary") == -1
    assert client.get("/investments").data.find(b"Admin Nifty Holding") == -1
    assert client.get("/classifications").data.find(b"ADMINONLYKEY") == -1
    assert b"Admin Secret Salary" not in client.get("/exports/transactions.csv").data

    # 3. Alice cannot access or mutate Admin's record IDs
    assert client.get("/accounts/1/edit").status_code == 404
    assert client.get("/transactions/1/edit").status_code == 404
    assert client.get("/transactions/1/delete").status_code == 404
    assert client.get("/investments/1/edit").status_code == 404
    assert client.get("/investments/1/valuation").status_code == 404

    # 4. Alice can create an account with the exact same name as Admin's account
    alice_acct = client.post(
        "/accounts/new",
        data={
            "name": "Shared Bank Name",
            "account_type": "SAVINGS",
            "opening_balance": "5000.00",
            "opening_balance_date": "2026-04-01",
            "is_active": "1",
        },
        follow_redirects=True,
    )
    assert alice_acct.status_code == 200
    assert b"Shared Bank Name" in alice_acct.data
    assert b"5,000.00" in alice_acct.data
    assert b"25,000.00" not in alice_acct.data

    # Alice records her own transaction on her own account (id=2)
    alice_txn = client.post(
        "/transactions/new",
        data={
            "transaction_date": "2026-04-06",
            "transaction_type": "EXPENSE",
            "amount": "450.00",
            "account_id": "2",
            "payment_mode": "UPI",
            "description": "Alice Coffee Shop",
        },
        follow_redirects=True,
    )
    assert alice_txn.status_code == 200
    assert b"Alice Coffee Shop" in alice_txn.data
    assert b"Admin Secret Salary" not in alice_txn.data

    # 5. Case-insensitive duplicate User ID rejected on /register
    client.post("/logout", follow_redirects=True)
    dup_reg = client.post(
        "/register",
        data={
            "user_id": "ALICE_USER",
            "password": "AnotherPass123",
            "confirm_password": "AnotherPass123",
        },
    )
    assert dup_reg.status_code == 200
    assert b"already taken" in dup_reg.data

    # 6. Admin logs back in and sees only Admin's data (never Alice's)
    client.post(
        "/login",
        data={"user_id": "Admin", "password": "Admin"},
        follow_redirects=True,
    )
    admin_txns = client.get("/transactions").data
    assert b"Admin Secret Salary" in admin_txns
    assert b"Alice Coffee Shop" not in admin_txns


def test_same_csv_fingerprint_allowed_across_different_users(app, client):
    csv_bytes = (
        b"transaction_date,transaction_type,amount_inr,account,category,description\n"
        b"2026-04-10,EXPENSE,300.00,My Wallet,Groceries,Identical Row\n"
    )

    # Admin creates account & imports CSV
    client.post("/login", data={"user_id": "Admin", "password": "Admin"})
    client.post(
        "/accounts/new",
        data={
            "name": "My Wallet",
            "account_type": "WALLET",
            "opening_balance": "1000.00",
            "opening_balance_date": "2026-04-01",
            "is_active": "1",
        },
    )
    p1 = client.post(
        "/imports/preview",
        data={
            "import_file": (io.BytesIO(csv_bytes), "dup_test.csv"),
            "auto_create_categories": "1",
        },
        content_type="multipart/form-data",
    )
    token1 = re.search(rb'name="preview_token" value="([a-f0-9]+)"', p1.data).group(1).decode()
    c1 = client.post(
        "/imports/commit",
        data={"preview_token": token1, "include_row": ["2"]},
        follow_redirects=True,
    )
    assert b"1 imported" in c1.data

    # Second user registers, creates account with same name, and imports the exact same CSV
    client.post("/logout")
    client.post(
        "/register",
        data={
            "user_id": "bob_user",
            "password": "BobPassword1",
            "confirm_password": "BobPassword1",
        },
    )
    client.post(
        "/accounts/new",
        data={
            "name": "My Wallet",
            "account_type": "WALLET",
            "opening_balance": "1000.00",
            "opening_balance_date": "2026-04-01",
            "is_active": "1",
        },
    )
    p2 = client.post(
        "/imports/preview",
        data={
            "import_file": (io.BytesIO(csv_bytes), "dup_test.csv"),
            "auto_create_categories": "1",
        },
        content_type="multipart/form-data",
    )
    assert b"NEW" in p2.data
    token2 = re.search(rb'name="preview_token" value="([a-f0-9]+)"', p2.data).group(1).decode()
    c2 = client.post(
        "/imports/commit",
        data={"preview_token": token2, "include_row": ["2"]},
        follow_redirects=True,
    )
    assert c2.status_code == 200
    assert b"1 imported" in c2.data


def test_admin_user_management_and_non_admin_restriction(app, client):
    # Register standard user -> cannot access /users
    client.post(
        "/register",
        data={
            "user_id": "standard_u",
            "password": "UserPass123",
            "confirm_password": "UserPass123",
        },
    )
    assert client.get("/users").status_code == 403

    # Standard user can update own credentials without changing Admin's .env
    cred_resp = client.post(
        "/account/credentials",
        data={
            "current_password": "UserPass123",
            "new_user_id": "standard_u2",
            "display_name": "Standard Two",
            "new_password": "NewUserPass456",
            "confirm_password": "NewUserPass456",
        },
        follow_redirects=True,
    )
    assert cred_resp.status_code == 200
    assert b"Your User ID and Password were updated successfully" in cred_resp.data
    assert not app.config["ENV_FILE_PATH"].exists()

    client.post("/logout")

    # Admin accesses /users, creates a user, deactivates & resets password
    client.post("/login", data={"user_id": "Admin", "password": "Admin"})
    users_page = client.get("/users")
    assert users_page.status_code == 200
    assert b"standard_u2" in users_page.data

    create_resp = client.post(
        "/users",
        data={
            "action": "create",
            "user_id": "charlie",
            "display_name": "Charlie",
            "password": "CharliePass1",
            "confirm_password": "CharliePass1",
        },
        follow_redirects=True,
    )
    assert create_resp.status_code == 200
    assert b"User &#39;charlie&#39; created successfully." in create_resp.data

    # Deactivate charlie (user pk=3: 1=Admin, 2=standard_u2, 3=charlie)
    deact = client.post(
        "/users",
        data={"action": "toggle_active", "target_user_pk": "3"},
        follow_redirects=True,
    )
    assert b"deactivated" in deact.data

    client.post("/logout")
    inactive_login = client.post(
        "/login", data={"user_id": "charlie", "password": "CharliePass1"}
    )
    assert b"Invalid User ID or Password" in inactive_login.data

    # Reactivate and reset password
    client.post("/login", data={"user_id": "Admin", "password": "Admin"})
    client.post(
        "/users",
        data={"action": "toggle_active", "target_user_pk": "3"},
        follow_redirects=True,
    )
    reset = client.post(
        "/users",
        data={
            "action": "reset_password",
            "target_user_pk": "3",
            "new_password": "ResetPass99",
            "confirm_password": "ResetPass99",
        },
        follow_redirects=True,
    )
    assert b"Password reset for user &#39;charlie&#39;" in reset.data

    client.post("/logout")
    new_login = client.post(
        "/login",
        data={"user_id": "charlie", "password": "ResetPass99"},
        follow_redirects=True,
    )
    assert new_login.status_code == 200
    assert b"Signed in as charlie." in new_login.data


def test_legacy_single_user_db_migrates_cleanly_with_all_data_preserved(tmp_path):
    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy_db)
    conn.executescript(
        """
        CREATE TABLE accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            account_type TEXT NOT NULL,
            institution TEXT,
            account_number_last4 TEXT,
            currency TEXT NOT NULL DEFAULT 'INR',
            opening_balance_paise INTEGER NOT NULL DEFAULT 0,
            opening_balance_date TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            notes TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category_type TEXT NOT NULL,
            parent_id INTEGER,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE UNIQUE INDEX uq_category_sibling ON categories(name, category_type, ifnull(parent_id, 0));
        CREATE TABLE investment_assets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            asset_class TEXT NOT NULL,
            symbol_or_identifier TEXT,
            investment_account_id INTEGER,
            units TEXT NOT NULL DEFAULT '0',
            average_cost_paise INTEGER NOT NULL DEFAULT 0,
            current_value_paise INTEGER NOT NULL DEFAULT 0,
            valuation_date TEXT,
            maturity_date TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            notes TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE import_batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_filename TEXT NOT NULL,
            source_format TEXT NOT NULL,
            rows_seen INTEGER NOT NULL DEFAULT 0,
            rows_imported INTEGER NOT NULL DEFAULT 0,
            rows_skipped INTEGER NOT NULL DEFAULT 0,
            rows_flagged_duplicate INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'COMPLETED',
            error_summary TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at TEXT
        );
        CREATE TABLE transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            transaction_date TEXT NOT NULL,
            transaction_type TEXT NOT NULL,
            amount_paise INTEGER NOT NULL,
            category_id INTEGER,
            account_id INTEGER NOT NULL,
            destination_account_id INTEGER,
            payment_mode TEXT NOT NULL DEFAULT 'OTHER',
            description TEXT,
            sub_category_text TEXT,
            is_recurring INTEGER NOT NULL DEFAULT 0,
            notes TEXT,
            import_batch_id INTEGER,
            import_fingerprint TEXT UNIQUE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE investment_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            transaction_id INTEGER NOT NULL UNIQUE,
            investment_asset_id INTEGER NOT NULL,
            activity_type TEXT NOT NULL,
            units TEXT NOT NULL DEFAULT '0',
            unit_price_paise INTEGER NOT NULL DEFAULT 0,
            charges_paise INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE valuation_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            investment_asset_id INTEGER NOT NULL,
            valuation_date TEXT NOT NULL,
            units TEXT NOT NULL DEFAULT '0',
            value_paise INTEGER NOT NULL,
            source TEXT,
            notes TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (investment_asset_id, valuation_date)
        );
        CREATE TABLE app_settings (
            setting_key TEXT PRIMARY KEY,
            setting_value TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        INSERT INTO accounts (id, name, account_type, opening_balance_paise, opening_balance_date)
        VALUES (1, 'Legacy HDFC', 'SAVINGS', 100000, '2026-01-01');
        INSERT INTO categories (id, name, category_type)
        VALUES (1, 'Legacy Salary', 'INCOME');
        INSERT INTO import_batches (id, source_filename, source_format, rows_seen, rows_imported, status)
        VALUES (1, 'legacy.csv', 'CSV', 1, 1, 'COMPLETED');
        INSERT INTO investment_assets (id, name, asset_class, units, current_value_paise, valuation_date)
        VALUES (1, 'Legacy Gold', 'GOLD', '2', 500000, '2026-02-01');
        INSERT INTO transactions (id, transaction_date, transaction_type, amount_paise, category_id, account_id, description, import_batch_id, import_fingerprint)
        VALUES (1, '2026-02-01', 'INCOME', 250000, 1, 1, 'Legacy Pay', 1, 'fp-legacy-1');
        INSERT INTO investment_transactions (id, transaction_id, investment_asset_id, activity_type, units)
        VALUES (1, 1, 1, 'OTHER', '0');
        INSERT INTO valuation_snapshots (id, investment_asset_id, valuation_date, units, value_paise)
        VALUES (1, 1, '2026-02-01', '2', 500000);
        INSERT INTO app_settings (setting_key, setting_value)
        VALUES ('currency', 'INR');
        """
    )
    conn.commit()
    conn.close()

    class MigratedConfig(TestConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{legacy_db.as_posix()}"
        CHARTS_DIR = tmp_path / "charts"
        INSTANCE_DIR = tmp_path / "instance"
        ENV_FILE_PATH = tmp_path / ".env"

    migrated_app = create_app(MigratedConfig)
    client = migrated_app.test_client()

    # Check foreign key integrity
    with migrated_app.app_context():
        from app.extensions import db_session

        fk_errors = db_session().execute(text("PRAGMA foreign_key_check")).fetchall()
        assert fk_errors == []

    # Admin sees all migrated data
    client.post("/login", data={"user_id": "Admin", "password": "Admin"})
    assert b"Legacy HDFC" in client.get("/accounts").data
    assert b"Legacy Pay" in client.get("/transactions").data
    assert b"Legacy Gold" in client.get("/investments").data

    # A new user created after migration has isolated empty workspace
    client.post("/logout")
    client.post(
        "/register",
        data={
            "user_id": "fresh_user",
            "password": "FreshPass1",
            "confirm_password": "FreshPass1",
        },
    )
    assert b"Legacy HDFC" not in client.get("/accounts").data
    assert b"Legacy Pay" not in client.get("/transactions").data
    assert b"Legacy Gold" not in client.get("/investments").data
