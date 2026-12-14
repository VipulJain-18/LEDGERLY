"""Tests for Groww-compatible investment Excel/CSV import and Excel workbook export."""

from __future__ import annotations

import io
import re

import openpyxl
from sqlalchemy import select

from app.models import InvestmentAsset, ValuationSnapshot
from app.services.investment_io import (
    build_investment_import_preview,
    commit_investment_preview,
    export_investments_workbook_bytes,
)


def _make_groww_xlsx(
    as_on_str: str = "13-12-2026",
    closing_price: float = 1757.3,
    closing_val: float = 22844.9,
) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Name", "Vipul Jain"])
    ws.append(["Unique Client Code", "6511852282"])
    ws.append([])
    ws.append([f"Holdings statement for stocks as on {as_on_str}"])
    ws.append([])
    ws.append(["Summary"])
    ws.append(["Invested Value", 20696.5])
    ws.append(["Closing Value", 29160.8])
    ws.append(["Unrealised P&L", 8464.3])
    ws.append([])
    ws.append(
        [
            "Stock Name",
            "ISIN",
            "Quantity",
            "Average buy price",
            "Buy value",
            "Closing price",
            "Closing value",
            "Unrealised P&L",
        ]
    )
    ws.append(
        [
            "LG ELECTRONICS INDIA LTD",
            "INE324D01010",
            13,
            1140,
            14820,
            closing_price,
            closing_val,
            round(closing_val - 14820, 2),
        ]
    )
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_groww_excel_import_upsert_and_export(session):
    # 1. Initial Groww statement import with inline Groww Demat account creation
    preview1 = build_investment_import_preview(
        session,
        filename="groww_holdings.xlsx",
        file_bytes=_make_groww_xlsx("13-12-2026", 1757.3, 22844.9),
        new_account_name="Groww Demat",
        new_account_type="EQUITY",
    )
    assert preview1.statement_date == "2026-12-13"
    assert preview1.client_code == "6511852282"
    assert preview1.holder_name == "Vipul Jain"
    assert preview1.new_count == 1
    assert preview1.update_count == 0
    assert preview1.error_count == 0

    r = preview1.rows[0]
    assert r.name == "LG ELECTRONICS INDIA LTD"
    assert r.symbol_or_identifier == "INE324D01010"
    assert r.units == "13"
    assert r.average_cost_paise == 114000
    assert r.current_value_paise == 2284490

    created, updated = commit_investment_preview(session, preview1, {r.row_number})
    assert (created, updated) == (1, 0)

    # 2. Re-import updated statement on a later date -> matches ISIN as UPDATE + records snapshot
    preview2 = build_investment_import_preview(
        session,
        filename="groww_holdings_dec20.xlsx",
        file_bytes=_make_groww_xlsx("20-12-2026", 1800.0, 23400.0),
    )
    assert preview2.statement_date == "2026-12-20"
    assert preview2.new_count == 0
    assert preview2.update_count == 1

    created2, updated2 = commit_investment_preview(
        session, preview2, {preview2.rows[0].row_number}
    )
    assert (created2, updated2) == (0, 1)

    asset = session.scalar(
        select(InvestmentAsset).where(InvestmentAsset.symbol_or_identifier == "INE324D01010")
    )
    assert asset is not None
    assert asset.current_value_paise == 2340000
    assert asset.valuation_date == "2026-12-20"

    snaps = list(
        session.scalars(
            select(ValuationSnapshot).where(ValuationSnapshot.investment_asset_id == asset.id)
        ).all()
    )
    assert len(snaps) == 2

    # 3. Export Groww-compatible Excel workbook
    xlsx_bytes = export_investments_workbook_bytes(session)
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    assert wb.sheetnames == ["Holdings_Statement", "Asset_Allocation"]

    ws = wb["Holdings_Statement"]
    assert ws["A10"].value == "LG ELECTRONICS INDIA LTD"
    assert ws["B10"].value == "INE324D01010"
    assert ws["E10"].value == "=C10*D10"
    assert ws["H10"].value == "=G10-E10"
    assert ws["B5"].value == "=SUM(E10:E10)"

    ws_alloc = wb["Asset_Allocation"]
    assert len(ws_alloc._charts) == 1


def test_investment_import_and_export_routes(auth_client):
    get_page = auth_client.get("/investments/import")
    assert get_page.status_code == 200
    assert b"Groww" in get_page.data

    xlsx_data = _make_groww_xlsx("13-12-2026", 1757.3, 22844.9)
    preview_resp = auth_client.post(
        "/investments/import/preview",
        data={
            "holdings_file": (io.BytesIO(xlsx_data), "groww.xlsx"),
            "default_asset_class": "EQUITY",
            "new_account_name": "Groww",
            "new_account_type": "EQUITY",
        },
        content_type="multipart/form-data",
    )
    assert preview_resp.status_code == 200
    assert b"LG ELECTRONICS INDIA LTD" in preview_resp.data

    match = re.search(rb'name="preview_token" value="([a-f0-9]+)"', preview_resp.data)
    assert match is not None
    token = match.group(1).decode("ascii")

    commit_resp = auth_client.post(
        "/investments/import/commit",
        data={"preview_token": token, "include_row": ["12"]},
        follow_redirects=True,
    )
    assert commit_resp.status_code == 200
    assert b"1 added" in commit_resp.data
    assert b"LG ELECTRONICS INDIA LTD" in commit_resp.data

    exp_resp = auth_client.get("/investments/export.xlsx")
    assert exp_resp.status_code == 200
    assert (
        exp_resp.headers["Content-Type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    wb = openpyxl.load_workbook(io.BytesIO(exp_resp.data))
    assert wb.sheetnames == ["Holdings_Statement", "Asset_Allocation"]
