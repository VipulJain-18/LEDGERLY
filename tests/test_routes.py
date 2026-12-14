"""End-to-end Flask route tests: auth gate, CRUD flows, delete confirmation, and no-JS checks."""

from __future__ import annotations

from pathlib import Path


def test_unauthenticated_requests_redirect_to_login(client):
    for path in ["/", "/dashboard", "/accounts", "/transactions", "/investments", "/imports"]:
        resp = client.get(path, follow_redirects=False)
        assert resp.status_code == 302
        assert "/login" in resp.headers["Location"]


def test_login_gate_and_full_ledger_flow(client):
    bad = client.post("/login", data={"user_id": "Admin", "password": "wrong"})
    assert bad.status_code == 200
    assert b"Invalid User ID or Password" in bad.data

    ok = client.post("/login", data={"user_id": "Admin", "password": "Admin"}, follow_redirects=True)
    assert ok.status_code == 200
    assert b"Financial Overview" in ok.data

    # Create account
    acct_resp = client.post(
        "/accounts/new",
        data={
            "name": "Kotak Savings",
            "account_type": "SAVINGS",
            "opening_balance": "10000.00",
            "opening_balance_date": "2026-04-01",
            "is_active": "1",
        },
        follow_redirects=True,
    )
    assert acct_resp.status_code == 200
    assert b"Kotak Savings" in acct_resp.data

    # Record transaction
    txn_resp = client.post(
        "/transactions/new",
        data={
            "transaction_date": "2026-04-05",
            "transaction_type": "EXPENSE",
            "amount": "550.00",
            "account_id": "1",
            "payment_mode": "UPI",
            "description": "Pharmacy",
        },
        follow_redirects=True,
    )
    assert txn_resp.status_code == 200
    assert b"Pharmacy" in txn_resp.data

    # Confirm delete page requires POST confirmation
    del_get = client.get("/transactions/1/delete")
    assert del_get.status_code == 200
    assert b"Confirm Permanent Delete" in del_get.data

    del_post = client.post("/transactions/1/delete", follow_redirects=True)
    assert del_post.status_code == 200
    assert b"Transaction deleted" in del_post.data

    # Charts serve valid PNG
    png = client.get("/dashboard/charts/cashflow.png")
    assert png.status_code == 200
    assert png.headers["Content-Type"] == "image/png"
    assert png.data[:8] == b"\x89PNG\r\n\x1a\n"


def test_categories_investments_imports_exports_and_dashboard_routes(auth_client):
    # Categories
    cat_resp = auth_client.post(
        "/categories",
        data={"name": "Cloud Hosting", "category_type": "EXPENSE"},
        follow_redirects=True,
    )
    assert cat_resp.status_code == 200
    assert b"Cloud Hosting" in cat_resp.data

    # Create account for import/export
    auth_client.post(
        "/accounts/new",
        data={
            "name": "Primary Bank",
            "account_type": "SAVINGS",
            "opening_balance": "50000.00",
            "opening_balance_date": "2026-04-01",
            "is_active": "1",
        },
        follow_redirects=True,
    )

    # Investments & Valuation Snapshot
    inv_resp = auth_client.post(
        "/investments/new",
        data={
            "name": "PPF Account",
            "asset_class": "OTHER",
            "units": "1",
            "average_cost": "150000.00",
            "current_value": "162000.00",
            "valuation_date": "2026-04-01",
            "is_active": "1",
        },
        follow_redirects=True,
    )
    assert inv_resp.status_code == 200
    assert b"PPF Account" in inv_resp.data

    val_resp = auth_client.post(
        "/investments/1/valuation",
        data={
            "valuation_date": "2026-04-15",
            "value_inr": "165000.00",
            "units": "1",
            "source": "Passbook",
        },
        follow_redirects=True,
    )
    assert val_resp.status_code == 200
    assert b"1,65,000.00" in val_resp.data

    # CSV Import Preview & Commit
    import io

    csv_bytes = (
        b"transaction_date,transaction_type,amount_inr,account,category,description\n"
        b"2026-04-12,INCOME,90000.00,Primary Bank,Salary,April Pay\n"
        b"2026-04-13,EXPENSE,1500.00,Primary Bank,Cloud Hosting,VPS Bill\n"
    )
    preview_resp = auth_client.post(
        "/imports/preview",
        data={
            "import_file": (io.BytesIO(csv_bytes), "april.csv"),
            "auto_create_categories": "1",
        },
        content_type="multipart/form-data",
    )
    assert preview_resp.status_code == 200
    assert b"April Pay" in preview_resp.data

    # Extract preview_token from rendered form
    import re

    match = re.search(rb'name="preview_token" value="([a-f0-9]+)"', preview_resp.data)
    assert match is not None
    token = match.group(1).decode("ascii")

    commit_resp = auth_client.post(
        "/imports/commit",
        data={"preview_token": token, "include_row": ["2", "3"]},
        follow_redirects=True,
    )
    assert commit_resp.status_code == 200
    assert b"2 imported" in commit_resp.data

    # Export CSV
    export_resp = auth_client.get("/exports/transactions.csv")
    assert export_resp.status_code == 200
    assert b"April Pay" in export_resp.data
    assert b"VPS Bill" in export_resp.data

    # Dashboard + Projections + Charts
    dash_resp = auth_client.get("/dashboard?period=all_time&proj_months=24&proj_return=10")
    assert dash_resp.status_code == 200
    assert b"Estimated Corpus Growth" in dash_resp.data or b"Projected Future Corpus" in dash_resp.data

    for chart_name in ("cashflow", "expenses", "allocation", "projection"):
        c_resp = auth_client.get(f"/dashboard/charts/{chart_name}.png")
        assert c_resp.status_code == 200
        assert c_resp.data[:8] == b"\x89PNG\r\n\x1a\n"


def test_zero_javascript_in_templates_and_static():
    app_dir = Path(__file__).resolve().parent.parent / "app"
    js_files = list(app_dir.rglob("*.js"))
    assert js_files == []

    for html_file in (app_dir / "templates").rglob("*.html"):
        text = html_file.read_text(encoding="utf-8").lower()
        assert "<script" not in text, f"Found <script> in {html_file}"
        assert "onclick=" not in text, f"Found onclick= in {html_file}"
        assert "onchange=" not in text, f"Found onchange= in {html_file}"
