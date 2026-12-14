"""Tests for transaction classification, counterparty settlement ledger, and 3-sheet Excel export."""

from __future__ import annotations

import io

import openpyxl

from app.services.classifier import (
    CustomRule,
    auto_classify_transactions,
    classify_transaction_text,
    compute_classification_report,
    extract_counterparty,
    save_custom_rules,
)
from app.services.excel_export import export_ledger_workbook_bytes
from app.services.ledger import TransactionFilter, create_account, create_transaction


def test_counterparty_extraction_and_auto_classification():
    assert (
        extract_counterparty(
            "UPI/DR/609126620631/SHORYA MANGAL/PUNB/7269001500012973/Paid via Navi UPI"
        )
        == "SHORYA MANGAL"
    )
    assert (
        extract_counterparty("IMPS-620312983567 -Groww Invest Tech Private Limited -CITI0000004")
        == "Groww Invest Tech Private Limited"
    )

    c1 = classify_transaction_text(
        description="UPI/DR/609354298893/DIGAMBER JAINATISHAY KSHETRA SRI MAHAVEERJI/Rent April 26",
        transaction_type="EXPENSE",
        payment_mode="UPI",
    )
    assert c1.category_name == "Rent & Accommodation"
    assert c1.bridge_group == "CORE_LIVING"

    c2 = classify_transaction_text(
        description="UPI/DR/646981903472/PREPCACS/HDFC/Paid via Navi UPI",
        transaction_type="EXPENSE",
        payment_mode="UPI",
    )
    assert c2.category_name == "Education, CA Exam & Books"

    c3 = classify_transaction_text(
        description="CASH DEP-SELF- Deoli",
        transaction_type="INCOME",
        payment_mode="CASH",
    )
    assert c3.category_name == "Self Transfers & Cash"
    assert c3.bridge_group == "SELF_CONTRA"

    c4 = classify_transaction_text(
        description="UPI/CR/001483184737/KANISHK JAIN/INDB/Paid via Navi UPI",
        transaction_type="INCOME",
        payment_mode="UPI",
    )
    assert c4.category_name == "Friends & Peer Settlements"
    assert c4.bridge_group == "PEER_SPLIT"

    c5 = classify_transaction_text(
        description="UPI/DR/609383671804/VIPUL JAIN/BARB/UPI",
        transaction_type="EXPENSE",
        payment_mode="UPI",
        account_holder_hint="Vipul Jain",
    )
    assert c5.category_name == "Self Transfers & Cash"


def test_auto_classify_custom_rules_bridge_and_excel_export(session):
    acct = create_account(
        session,
        name="AU Small Finance Bank",
        account_type="SAVINGS",
        opening_balance_paise=2809177,
        opening_balance_date="2026-04-01",
        institution="AU Small Finance Bank",
    )

    # Create uncategorized bank-style transactions
    create_transaction(
        session,
        transaction_date="2026-04-01",
        transaction_type="EXPENSE",
        amount_paise=20000,
        account_id=acct.id,
        payment_mode="UPI",
        description="UPI/DR/609126620631/SHORYA MANGAL/PUNB/Paid via Navi UPI",
        notes="Ref: UPI001967544388",
    )
    create_transaction(
        session,
        transaction_date="2026-04-02",
        transaction_type="INCOME",
        amount_paise=500000,
        account_id=acct.id,
        payment_mode="UPI",
        description="UPI/CR/001483184737/KANISHK JAIN/INDB/Paid via Navi UPI",
        notes="Ref: UPI001465511482",
    )
    create_transaction(
        session,
        transaction_date="2026-04-03",
        transaction_type="EXPENSE",
        amount_paise=350000,
        account_id=acct.id,
        payment_mode="UPI",
        description="UPI/DR/609354298893/DIGAMBER JAINATISHAY KSHETRA SRI MAHAVEERJI/Rent April",
        notes="Ref: UPI000714111164",
    )
    create_transaction(
        session,
        transaction_date="2026-04-04",
        transaction_type="EXPENSE",
        amount_paise=150000,
        account_id=acct.id,
        payment_mode="UPI",
        description="UPI/DR/999/CUSTOM HOST/Paid via UPI",
    )

    save_custom_rules(
        session,
        [
            CustomRule(
                keyword="CUSTOM HOST",
                category_name="Family & Home Remittances",
                sub_category="Custom Family Support",
                relationship_group="Family",
            )
        ],
    )

    updated = auto_classify_transactions(session, overwrite_existing=False)
    assert updated == 4

    cat_rows, bridge_rows, peer_rows = compute_classification_report(
        session, TransactionFilter(account_id=acct.id)
    )
    cat_names = {r.category_name for r in cat_rows}
    assert "Friends & Peer Settlements" in cat_names
    assert "Rent & Accommodation" in cat_names
    assert "Family & Home Remittances" in cat_names

    bridge_by_code = {b.code: b for b in bridge_rows}
    assert bridge_by_code["A"].outflow_paise == 350000  # Core Living = Rent
    assert bridge_by_code["C"].inflow_paise == 500000   # Peer received
    assert bridge_by_code["C"].outflow_paise == 20000   # Peer sent
    assert bridge_by_code["D"].outflow_paise == 150000  # Family custom rule

    peers_by_name = {p.person_entity.upper(): p for p in peer_rows}
    assert peers_by_name["KANISHK JAIN"].status == "Net Received"
    assert peers_by_name["SHORYA MANGAL"].status == "Net Paid / Receivable"

    # Generate 3-sheet Excel workbook
    xlsx_bytes = export_ledger_workbook_bytes(session, TransactionFilter(account_id=acct.id))
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    assert wb.sheetnames == ["Summary", "Base_Statement", "Peer_&_Counterparty"]

    ws_sum = wb["Summary"]
    assert ws_sum["B6"].value == "=Base_Statement!C3"
    assert "=SUM(Base_Statement!K6:K9)" == ws_sum["D6"].value
    assert len(ws_sum._charts) == 3

    ws_base = wb["Base_Statement"]
    assert ws_base.freeze_panes == "A6"
    assert ws_base.auto_filter.ref == "A5:N10"
    assert ws_base["C6"].value == '=TEXT(B6,"mmm-yyyy")'
    assert ws_base["I6"].value == '=IF(K6>0,"Inflow","Outflow")'

    ws_peer = wb["Peer_&_Counterparty"]
    assert "=SUMIF(Base_Statement!$F$6:$F$9" in str(ws_peer["E6"].value)


def test_classification_and_excel_routes(auth_client):
    auth_client.post(
        "/accounts/new",
        data={
            "name": "AU Bank",
            "account_type": "SAVINGS",
            "opening_balance": "10000.00",
            "opening_balance_date": "2026-04-01",
            "is_active": "1",
        },
        follow_redirects=True,
    )
    auth_client.post(
        "/transactions/new",
        data={
            "transaction_date": "2026-04-05",
            "transaction_type": "EXPENSE",
            "amount": "125.00",
            "account_id": "1",
            "payment_mode": "UPI",
            "description": "UPI/DR/123456/ZOMATO/Paid via Navi UPI",
        },
        follow_redirects=True,
    )

    run_resp = auth_client.post(
        "/classifications/run",
        data={"overwrite": "0", "account_holder_hint": "Vipul"},
        follow_redirects=True,
    )
    assert run_resp.status_code == 200
    assert b"Dining, Food &amp; Groceries" in run_resp.data

    add_rule_resp = auth_client.post(
        "/classifications/rules/add",
        data={
            "keyword": "TESTKEY",
            "category_name": "Bills, Recharges & Fees",
            "sub_category": "Utility",
        },
        follow_redirects=True,
    )
    assert add_rule_resp.status_code == 200
    assert b"TESTKEY" in add_rule_resp.data

    del_rule_resp = auth_client.post(
        "/classifications/rules/delete",
        data={"rule_index": "0"},
        follow_redirects=True,
    )
    assert del_rule_resp.status_code == 200
    assert b"Removed rule" in del_rule_resp.data

    xlsx_resp = auth_client.get("/exports/ledger.xlsx")
    assert xlsx_resp.status_code == 200
    assert (
        xlsx_resp.headers["Content-Type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.data))
    assert wb.sheetnames == ["Summary", "Base_Statement", "Peer_&_Counterparty"]
