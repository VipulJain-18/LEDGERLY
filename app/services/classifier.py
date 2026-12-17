"""Automatic transaction classification, counterparty extraction, and accounting bridge analytics."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import and_, select
from sqlalchemy.orm import Session, joinedload

from app.models import Account, Category, InvestmentTransaction, Transaction
from app.services.ledger import (
    TransactionFilter,
    build_transaction_query,
    create_category,
    get_app_setting,
    resolve_user_id,
    set_app_setting,
)

# Canonical classification catalog matching Indian personal finance & cash-flow bridge
CATEGORY_META: dict[str, tuple[str, str, str]] = {
    # category_name: (flow_nature, accounting_note, bridge_group)
    "Friends & Peer Settlements": (
        "Two-Way / Split",
        "Receivable/Payable clearing with peers and split bills",
        "PEER_SPLIT",
    ),
    "Self Transfers & Cash": (
        "Contra / Internal",
        "Contra entries: self cash deposits, ATM withdrawals & own bank transfers",
        "SELF_CONTRA",
    ),
    "Family & Home Remittances": (
        "Family Support",
        "Family transfers, home support & relative remittances",
        "FAMILY",
    ),
    "Investments, IPO & Dividends": (
        "Capital / Investment",
        "Brokerage payouts, FD bookings, IPO mandates & equity dividends",
        "INVESTMENT",
    ),
    "Rent & Accommodation": (
        "Living Expense",
        "Monthly PG, hostel or house rent payments",
        "CORE_LIVING",
    ),
    "Education, CA Exam & Books": (
        "Professional / Study",
        "Test series, exam fees, books, printing & stationery",
        "CORE_LIVING",
    ),
    "Bills, Recharges & Fees": (
        "Utility & Bills",
        "Bill payments, mobile/data recharges & government fees",
        "CORE_LIVING",
    ),
    "Dining, Food & Groceries": (
        "Living Expense",
        "Food delivery, restaurants, snacks, dairy & groceries",
        "CORE_LIVING",
    ),
    "Shopping & Personal Care": (
        "Discretionary",
        "Retail shopping, eyewear, e-commerce & grooming",
        "CORE_LIVING",
    ),
    "Medical & Healthcare": (
        "Healthcare",
        "Hospital OPD consultations, pharmacy & medicines",
        "CORE_LIVING",
    ),
    "Travel, Fuel & Vehicle": (
        "Transport",
        "Bus/train tickets, cabs, fuel & vehicle maintenance",
        "CORE_LIVING",
    ),
    "Bank Charges & Fees": (
        "Bank Charges",
        "SMS alert charges & annual debit card fees",
        "CORE_LIVING",
    ),
    "Donations & Religious": (
        "Charity",
        "Temple, trust & charitable donations",
        "CORE_LIVING",
    ),
    "Bank Interest & Cashbacks": (
        "Other Income",
        "Monthly savings interest payouts & UPI/card rewards",
        "PURE_INCOME",
    ),
    "Refunds & Cashbacks": (
        "Refund",
        "Merchant and e-commerce order refund reversals",
        "PURE_INCOME",
    ),
    "Salary": (
        "Primary Income",
        "Regular employment salary credits",
        "PURE_INCOME",
    ),
    "Freelance & Consulting": (
        "Primary Income",
        "Freelance, consulting & professional income",
        "PURE_INCOME",
    ),
    "Business Income": (
        "Primary Income",
        "Business receipts and client payments",
        "PURE_INCOME",
    ),
    "Interest & Dividends": (
        "Other Income",
        "Interest and dividend income",
        "PURE_INCOME",
    ),
    "Other Income": (
        "Other Income",
        "Miscellaneous pure income",
        "PURE_INCOME",
    ),
    "Uncategorized": (
        "Unclassified",
        "Transactions not yet assigned to a category",
        "CORE_LIVING",
    ),
}

# Ordered keyword rules: (keywords_tuple, category_name, sub_category, optional_txn_type_filter)
DEFAULT_RULES: list[tuple[tuple[str, ...], str, str, str | None]] = [
    # 0. Primary Income
    (("salary", "payroll", "stipend"), "Salary", "Monthly Salary", "INCOME"),
    # 1. Refunds & Reversals (high priority so refunds don't fall into shopping)
    (("refund of", "refund", "reversal"), "Refunds & Cashbacks", "Merchant / Order Refund", "INCOME"),
    # 2. Bank Interest, Cashbacks & Charges
    (("monthly interest payout", "interest payout", "int.pd", "savings interest"), "Bank Interest & Cashbacks", "Savings Account Interest", "INCOME"),
    (("one97 communications", "google india digital", "cashback", "reward"), "Bank Interest & Cashbacks", "UPI Cashbacks & Rewards", "INCOME"),
    (("sms_alert_charge", "sms alert", "debit card fee", "annual fee", "bank charge"), "Bank Charges & Fees", "SMS Alert & Debit Card Fees", "EXPENSE"),
    # 3. Self Transfers & Cash
    (("cash dep-self", "cash dep", "self cash"), "Self Transfers & Cash", "Self Cash Deposit", None),
    (("atw-", "atm cash", "iccw", "atm withdrawal"), "Self Transfers & Cash", "ATM Cash Withdrawal", None),
    # 4. Investments, IPO & Dividends
    (("upi/ipo", "ipo mandate", "ipo26", "funds management", "bonfiglioli"), "Investments, IPO & Dividends", "IPO Application Mandate", None),
    (("groww", "zerodha", "kite", "upstox", "angel one"), "Investments, IPO & Dividends", "Brokerage Payout / Investment", None),
    (("initial payin fd", "fd booking", "fixed deposit"), "Investments, IPO & Dividends", "Fixed Deposit Investment", None),
    (("ach cr", "dividend", "div "), "Investments, IPO & Dividends", "Equity Dividends", "INCOME"),
    # 5. Rent & Accommodation
    (("mahaveerji", "hostel", "pg rent", "rent "), "Rent & Accommodation", "Hostel / PG Rent", "EXPENSE"),
    # 6. Education, CA Exam & Books
    (("prepcacs", "coaching", "academy", "test series"), "Education, CA Exam & Books", "Coaching / Test Series", None),
    (("institute of chartered accountants", "icai", "exam fee"), "Education, CA Exam & Books", "Exam / Membership Fee", None),
    (("books", "book ", "stationer", "print shack", "shivam computer", "stamp", "vee kay"), "Education, CA Exam & Books", "Books, Printing & Stationery", None),
    # 7. Bills, Recharges & Govt Fees
    (("navi bill", "bill payment", "credit card bill"), "Bills, Recharges & Fees", "Credit Card / Utility Bill Payment", None),
    (("mobilerecharge", "recharge", "reliance jio", "jio", "airtel", "euronet"), "Bills, Recharges & Fees", "Mobile & Data Recharge", None),
    (("uidai", "traffic police", "challan", "parviom", "amazon pay"), "Bills, Recharges & Fees", "Govt Services & Misc Fees", "EXPENSE"),
    # 8. Medical & Healthcare
    (("apex hospitals", "hospital", "clinic", "opd"), "Medical & Healthcare", "Hospital OPD Consultation", None),
    (("curetino", "tata1mg", "1mg", "patanjali", "medicose", "pharma", "medical", "chemist"), "Medical & Healthcare", "Pharmacy & Medicines", None),
    # 9. Travel, Fuel & Vehicle
    (("rsrtc", "rajasthan stateroad", "amazon pay trains", "irctc", "train", "bus "), "Travel, Fuel & Vehicle", "Bus & Train Tickets", None),
    (("uber", "ola", "rapido", "taxi", "cab "), "Travel, Fuel & Vehicle", "Cab & Local Commute", None),
    (("indianoil", "petrol", "diesel", "fuel", "tyre", "motors"), "Travel, Fuel & Vehicle", "Fuel & Vehicle Maintenance", None),
    # 10. Dining, Food & Groceries
    (("zomato", "swiggy"), "Dining, Food & Groceries", "Online Food Delivery", None),
    (("hotel rangmahal", "restaurant", "hotel", "dhaba", "cafe"), "Dining, Food & Groceries", "Hotel & Restaurant Dining", None),
    (("kulfi", "juice", "namkin", "bakers", "golgape", "chaat", "waffle", "sweet"), "Dining, Food & Groceries", "Snacks, Sweets & Cafe", None),
    (("kirana", "provision", "smart point", "sahkari upbhokta", "dairy", "grocer", "supermarket", "mart"), "Dining, Food & Groceries", "Groceries & Daily Provisions", None),
    # 11. Shopping & Personal Care
    (("lenskart",), "Shopping & Personal Care", "Eyewear (Lenskart)", None),
    (("parlour", "salon", "barber", "grooming"), "Shopping & Personal Care", "Grooming & Salon", None),
    (("flipkart", "amazon", "fancy store", "myntra", "ajio", "vishwakarma enterprises"), "Shopping & Personal Care", "Retail & General Shopping", None),
    # 12. Donations & Religious
    (("mandir trust", "vimalnath", "swasti dham", "temple", "donation"), "Donations & Religious", "Temple / Trust Donation", None),
]

DEFAULT_COUNTERPARTY_STOPWORDS = {
    "upi",
    "dr",
    "cr",
    "ipo",
    "neft",
    "imps",
    "rtgs",
    "atm",
    "atw",
    "pos",
    "ach",
    "cash",
    "self",
    "paid",
    "payment",
    "sent",
    "pay",
    "transfer",
    "au",
    "jagatpura",
}

FAMILY_KEYWORDS_DEFAULT = ("gunamala", "shanta jain", "bhupendra", "rajendra kumar", "shushil kumar", "vidhan jain", "ajit kumar")


@dataclass(frozen=True)
class CustomRule:
    """User-defined keyword classification rule."""

    keyword: str
    category_name: str
    sub_category: str
    relationship_group: str = ""  # Optional: Friend / Peer, Family, Accommodation / Rent, Brokerage / Investments


@dataclass(frozen=True)
class ClassificationResult:
    """Output of classifying a transaction narration."""

    category_name: str
    sub_category_text: str
    flow_nature: str
    bridge_group: str
    counterparty: str
    payment_mode: str


@dataclass(frozen=True)
class CategoryClassificationRow:
    """Aggregated category row matching Summary Section 1."""

    category_name: str
    flow_nature: str
    accounting_note: str
    bridge_group: str
    txn_count: int
    inflow_paise: int
    inflow_pct: Decimal
    outflow_paise: int
    outflow_pct: Decimal
    net_paise: int
    avg_txn_paise: int


@dataclass(frozen=True)
class AccountingBridgeRow:
    """Personal Accounting Bridge group row matching Summary Section 2."""

    code: str
    group_name: str
    included_categories: str
    inflow_paise: int
    outflow_paise: int
    net_paise: int
    outflow_share_pct: Decimal


@dataclass(frozen=True)
class PeerCounterpartyRow:
    """Counterparty net settlement row matching Peer_&_Counterparty sheet."""

    person_entity: str
    relationship_group: str
    matched_keyword: str
    txn_count: int
    received_paise: int
    sent_paise: int
    net_paise: int
    status: str
    notes: str


def extract_counterparty(description: str | None, payment_mode: str = "") -> str:
    """Extract clean counterparty/merchant name from Indian bank statement narrations."""
    desc = re.sub(r"\s+", " ", (description or "").strip())
    if not desc:
        return "—"

    upper = desc.upper()
    if upper.startswith("UPI/"):
        parts = desc.split("/")
        if len(parts) >= 4 and parts[3].strip():
            return parts[3].strip()
    if upper.startswith("IMPS-") or upper.startswith("IMPS/"):
        chunks = [c.strip() for c in desc.split("-") if c.strip()]
        if len(chunks) >= 3:
            return chunks[2]
    if upper.startswith("NEFT"):
        chunks = [c.strip() for c in desc.split("-") if c.strip()]
        if len(chunks) >= 3:
            return chunks[2]
    if "CASH DEP-SELF" in upper:
        return "Self Cash Deposit"
    if upper.startswith("ATW-") or "ATM CASH" in upper:
        return "ATM Cash Withdrawal"
    if "MONTHLY INTEREST PAYOUT" in upper or "SMS_ALERT_CHARGE" in upper or "DEBIT CARD FEE" in upper:
        return "Bank"
    if upper.startswith("ACH CR "):
        return desc[7:].strip()
    if upper.startswith("INITIAL PAYIN FD"):
        return "Fixed Deposit"

    # Trim overly long generic descriptions
    return desc[:60]


def extract_ref_from_notes(notes: str | None) -> str:
    """Extract Ref: token from transaction notes if present."""
    if not notes:
        return ""
    match = re.search(r"Ref:\s*([^\s|]+)", notes)
    if match:
        return match.group(1).strip()
    return notes.strip()


def load_custom_rules(session: Session, *, user_id: int | None = None) -> list[CustomRule]:
    """Load user-configured classification rules from app_settings."""
    raw = get_app_setting(session, "custom_classification_rules", "[]", user_id=user_id)
    try:
        items = json.loads(raw)
        return [
            CustomRule(
                keyword=str(item.get("keyword", "")).strip(),
                category_name=str(item.get("category_name", "")).strip(),
                sub_category=str(item.get("sub_category", "")).strip(),
                relationship_group=str(item.get("relationship_group", "")).strip(),
            )
            for item in items
            if str(item.get("keyword", "")).strip() and str(item.get("category_name", "")).strip()
        ]
    except Exception:
        return []


def save_custom_rules(
    session: Session, rules: list[CustomRule], *, user_id: int | None = None
) -> None:
    """Persist user-configured classification rules in app_settings."""
    payload = [
        {
            "keyword": r.keyword,
            "category_name": r.category_name,
            "sub_category": r.sub_category,
            "relationship_group": r.relationship_group,
        }
        for r in rules
    ]
    set_app_setting(session, "custom_classification_rules", json.dumps(payload), user_id=user_id)


def infer_detailed_payment_mode(description: str | None, stored_mode: str) -> str:
    """Return a clean human-readable payment channel label for reports & Excel."""
    desc_upper = (description or "").upper()
    if "UPI/IPO" in desc_upper:
        return "UPI IPO"
    if "CASH DEP" in desc_upper:
        return "Cash Deposit"
    if "ATW-" in desc_upper or "ATM CASH" in desc_upper or "ATM WITHDRAWAL" in desc_upper:
        return "ATM Withdrawal"
    if "INITIAL PAYIN FD" in desc_upper or "FD BOOKING" in desc_upper:
        return "FD Booking"
    if "MONTHLY INTEREST PAYOUT" in desc_upper:
        return "Bank Interest"
    if "SMS_ALERT" in desc_upper or "DEBIT CARD FEE" in desc_upper:
        return "Bank Charge"
    if "ACH CR" in desc_upper:
        return "ACH / Dividend"
    if desc_upper.startswith("IMPS"):
        return "IMPS"
    if desc_upper.startswith("NEFT"):
        return "NEFT"
    if desc_upper.startswith("NDA-") or desc_upper.startswith("RDE-") or stored_mode == "CARD":
        return "Debit Card POS"
    if stored_mode == "UPI" or desc_upper.startswith("UPI/"):
        return "UPI"
    if stored_mode == "BANK_TRANSFER":
        return "Bank Transfer"
    if stored_mode == "CASH":
        return "Cash"
    if stored_mode == "AUTO_DEBIT":
        return "Auto Debit"
    if stored_mode == "CHEQUE":
        return "Cheque"
    return stored_mode.replace("_", " ").title() if stored_mode else "Other"


def classify_transaction_text(
    *,
    description: str | None,
    transaction_type: str,
    payment_mode: str = "OTHER",
    account_name: str = "",
    account_holder_hint: str = "",
    custom_rules: list[CustomRule] | None = None,
) -> ClassificationResult:
    """Classify a transaction into Category, Sub-Category, Flow Nature, and Counterparty."""
    desc = re.sub(r"\s+", " ", (description or "").strip())
    desc_lower = desc.lower()
    counterparty = extract_counterparty(desc, payment_mode)
    cp_lower = counterparty.lower()
    detailed_mode = infer_detailed_payment_mode(desc, payment_mode)

    if transaction_type == "TRANSFER":
        meta = CATEGORY_META["Self Transfers & Cash"]
        return ClassificationResult(
            category_name="Self Transfers & Cash",
            sub_category_text="Own Bank Account Transfer",
            flow_nature=meta[0],
            bridge_group=meta[2],
            counterparty=counterparty,
            payment_mode=detailed_mode,
        )

    if transaction_type == "INVESTMENT":
        meta = CATEGORY_META["Investments, IPO & Dividends"]
        return ClassificationResult(
            category_name="Investments, IPO & Dividends",
            sub_category_text="Investment / Brokerage Activity",
            flow_nature=meta[0],
            bridge_group=meta[2],
            counterparty=counterparty,
            payment_mode=detailed_mode,
        )

    # 1. Check user-defined custom rules first
    for rule in custom_rules or []:
        if rule.keyword.lower() in desc_lower or rule.keyword.lower() in cp_lower:
            meta = CATEGORY_META.get(rule.category_name, ("Custom", "", "CORE_LIVING"))
            return ClassificationResult(
                category_name=rule.category_name,
                sub_category_text=rule.sub_category or rule.category_name,
                flow_nature=meta[0],
                bridge_group=meta[2],
                counterparty=counterparty,
                payment_mode=detailed_mode,
            )

    # 2. Check self-transfer by account name or holder hint
    if account_holder_hint and account_holder_hint.strip().lower() in cp_lower:
        meta = CATEGORY_META["Self Transfers & Cash"]
        return ClassificationResult(
            category_name="Self Transfers & Cash",
            sub_category_text="Own Bank Account Transfer",
            flow_nature=meta[0],
            bridge_group=meta[2],
            counterparty=counterparty,
            payment_mode=detailed_mode,
        )

    # 3. Check built-in keyword rules
    for keywords, cat_name, sub_cat, type_filter in DEFAULT_RULES:
        if type_filter and type_filter != transaction_type:
            continue
        if any(kw in desc_lower for kw in keywords):
            meta = CATEGORY_META.get(cat_name, ("Other", "", "CORE_LIVING"))
            return ClassificationResult(
                category_name=cat_name,
                sub_category_text=sub_cat,
                flow_nature=meta[0],
                bridge_group=meta[2],
                counterparty=counterparty,
                payment_mode=detailed_mode,
            )

    # 4. Family default heuristics
    if any(kw in desc_lower for kw in FAMILY_KEYWORDS_DEFAULT):
        meta = CATEGORY_META["Family & Home Remittances"]
        return ClassificationResult(
            category_name="Family & Home Remittances",
            sub_category_text=f"Family Transfer ({counterparty[:30]})",
            flow_nature=meta[0],
            bridge_group=meta[2],
            counterparty=counterparty,
            payment_mode=detailed_mode,
        )

    # 5. Person-to-person UPI transfers fallback to Friends & Peer Settlements
    if desc_lower.startswith("upi/") and counterparty != "—":
        sub = "Peer Receipt / Split Settlement" if transaction_type == "INCOME" else "Peer Transfer / Split Payment"
        meta = CATEGORY_META["Friends & Peer Settlements"]
        return ClassificationResult(
            category_name="Friends & Peer Settlements",
            sub_category_text=sub,
            flow_nature=meta[0],
            bridge_group=meta[2],
            counterparty=counterparty,
            payment_mode=detailed_mode,
        )

    fallback = "Other Income" if transaction_type == "INCOME" else "Uncategorized"
    meta = CATEGORY_META[fallback]
    return ClassificationResult(
        category_name=fallback,
        sub_category_text="",
        flow_nature=meta[0],
        bridge_group=meta[2],
        counterparty=counterparty,
        payment_mode=detailed_mode,
    )


def auto_classify_transactions(
    session: Session,
    *,
    overwrite_existing: bool = False,
    account_holder_hint: str = "",
    user_id: int | None = None,
) -> int:
    """Classify uncategorized (or all) INCOME/EXPENSE transactions using classification rules."""
    owner_id = resolve_user_id(session, user_id)
    custom_rules = load_custom_rules(session, user_id=owner_id)
    stmt = (
        select(Transaction)
        .options(joinedload(Transaction.account), joinedload(Transaction.category))
        .where(
            Transaction.user_id == owner_id,
            Transaction.transaction_type.in_(("INCOME", "EXPENSE")),
        )
    )
    if not overwrite_existing:
        stmt = stmt.where(Transaction.category_id.is_(None))

    txns = list(session.scalars(stmt).all())
    if not txns:
        return 0

    categories_by_key = {
        (c.category_type, c.name.strip().lower()): c
        for c in session.scalars(select(Category).where(Category.user_id == owner_id)).all()
    }

    updated_count = 0
    for txn in txns:
        res = classify_transaction_text(
            description=txn.description,
            transaction_type=txn.transaction_type,
            payment_mode=txn.payment_mode,
            account_name=txn.account.name if txn.account else "",
            account_holder_hint=account_holder_hint,
            custom_rules=custom_rules,
        )
        if res.category_name == "Uncategorized":
            continue

        key = (txn.transaction_type, res.category_name.strip().lower())
        cat_obj = categories_by_key.get(key)
        if cat_obj is None:
            cat_obj = create_category(
                session,
                name=res.category_name,
                category_type=txn.transaction_type,
                user_id=owner_id,
            )
            categories_by_key[key] = cat_obj

        txn.category_id = cat_obj.id
        if res.sub_category_text and (overwrite_existing or not txn.sub_category_text):
            txn.sub_category_text = res.sub_category_text
        updated_count += 1

    session.flush()
    return updated_count


def _txn_inflow_outflow_paise(
    txn: Transaction, scoped_account_id: int | None = None
) -> tuple[int, int]:
    """Return (inflow_paise, outflow_paise) for a transaction in cash-flow summaries."""
    amt = int(txn.amount_paise)
    if txn.transaction_type == "INCOME":
        return amt, 0
    if txn.transaction_type == "EXPENSE":
        return 0, amt
    if txn.transaction_type == "INVESTMENT":
        if txn.investment_detail and txn.investment_detail.activity_type in (
            "SELL",
            "DIVIDEND",
            "INTEREST",
            "MATURITY",
        ):
            return amt, 0
        return 0, amt
    # TRANSFER
    if scoped_account_id is not None:
        if txn.destination_account_id == scoped_account_id:
            return amt, 0
        return 0, amt
    # Unscoped consolidated transfer moves money internally (0 net cash flow)
    return amt, amt


def _effective_category_name(txn: Transaction) -> str:
    if txn.category is not None:
        return txn.category.name
    if txn.transaction_type == "TRANSFER":
        return "Self Transfers & Cash"
    if txn.transaction_type == "INVESTMENT":
        return "Investments, IPO & Dividends"
    return "Uncategorized"


def compute_classification_report(
    session: Session,
    filters: TransactionFilter | None = None,
    *,
    user_id: int | None = None,
) -> tuple[list[CategoryClassificationRow], list[AccountingBridgeRow], list[PeerCounterpartyRow]]:
    """Compute category classification table, personal accounting bridge, and peer/counterparty ledger."""
    owner_id = resolve_user_id(
        session,
        user_id if user_id is not None else (filters.user_id if filters else None),
    )
    active_filters = replace(filters or TransactionFilter(), user_id=owner_id)
    stmt, _ = build_transaction_query(active_filters, user_id=owner_id)
    txns = list(session.scalars(stmt).all())
    custom_rules = load_custom_rules(session, user_id=owner_id)

    # 1. Category classification aggregation
    cat_buckets: dict[str, dict[str, int]] = {}
    total_inflow = 0
    total_outflow = 0

    for txn in txns:
        cat_name = _effective_category_name(txn)
        inflow, outflow = _txn_inflow_outflow_paise(txn, active_filters.account_id)
        bucket = cat_buckets.setdefault(cat_name, {"count": 0, "inflow": 0, "outflow": 0})
        bucket["count"] += 1
        bucket["inflow"] += inflow
        bucket["outflow"] += outflow
        total_inflow += inflow
        total_outflow += outflow

    category_rows: list[CategoryClassificationRow] = []
    for cat_name, stats in cat_buckets.items():
        meta = CATEGORY_META.get(cat_name, ("Custom", "User-defined category", "CORE_LIVING"))
        cnt = stats["count"]
        inf = stats["inflow"]
        out = stats["outflow"]
        inf_pct = (
            (Decimal(inf) / Decimal(total_inflow) * Decimal("100")).quantize(
                Decimal("0.1"), rounding=ROUND_HALF_UP
            )
            if total_inflow > 0
            else Decimal("0.0")
        )
        out_pct = (
            (Decimal(out) / Decimal(total_outflow) * Decimal("100")).quantize(
                Decimal("0.1"), rounding=ROUND_HALF_UP
            )
            if total_outflow > 0
            else Decimal("0.0")
        )
        avg = (
            int(((Decimal(inf + out)) / Decimal(cnt)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            if cnt > 0
            else 0
        )
        category_rows.append(
            CategoryClassificationRow(
                category_name=cat_name,
                flow_nature=meta[0],
                accounting_note=meta[1],
                bridge_group=meta[2],
                txn_count=cnt,
                inflow_paise=inf,
                inflow_pct=inf_pct,
                outflow_paise=out,
                outflow_pct=out_pct,
                net_paise=inf - out,
                avg_txn_paise=avg,
            )
        )

    category_rows.sort(key=lambda r: (r.outflow_paise + r.inflow_paise), reverse=True)

    # 2. Personal Accounting Bridge
    bridge_defs = [
        ("A", "Core Personal Living & Study Expenses", "CORE_LIVING"),
        ("B", "Pure Income, Cashbacks & Refunds", "PURE_INCOME"),
        ("C", "Peer & Friend Split Settlements (Net)", "PEER_SPLIT"),
        ("D", "Family & Home Remittances (Net)", "FAMILY"),
        ("E", "Self Contra Transfers & Cash Operations", "SELF_CONTRA"),
        ("F", "Investments, IPO Mandates & Dividends", "INVESTMENT"),
    ]
    bridge_rows: list[AccountingBridgeRow] = []
    for code, title, group_key in bridge_defs:
        matching = [r for r in category_rows if r.bridge_group == group_key]
        inf = sum(r.inflow_paise for r in matching)
        out = sum(r.outflow_paise for r in matching)
        cats_label = ", ".join(r.category_name for r in matching) if matching else "None in period"
        share = (
            (Decimal(out) / Decimal(total_outflow) * Decimal("100")).quantize(
                Decimal("0.1"), rounding=ROUND_HALF_UP
            )
            if total_outflow > 0
            else Decimal("0.0")
        )
        bridge_rows.append(
            AccountingBridgeRow(
                code=code,
                group_name=title,
                included_categories=cats_label,
                inflow_paise=inf,
                outflow_paise=out,
                net_paise=inf - out,
                outflow_share_pct=share,
            )
        )

    # 3. Peer, Friend & Family Counterparty Settlement Ledger
    rule_group_by_kw = {
        r.keyword.lower(): r.relationship_group
        for r in custom_rules
        if r.relationship_group
    }
    cp_buckets: dict[str, dict] = {}
    for txn in txns:
        cat_name = _effective_category_name(txn)
        meta = CATEGORY_META.get(cat_name, ("Custom", "", "CORE_LIVING"))
        bridge_group = meta[2]
        if bridge_group not in ("PEER_SPLIT", "FAMILY") and cat_name not in (
            "Rent & Accommodation",
            "Investments, IPO & Dividends",
        ):
            continue

        cp = extract_counterparty(txn.description, txn.payment_mode)
        if cp in ("—", "Bank", "Self Cash Deposit", "ATM Cash Withdrawal", "Fixed Deposit"):
            continue
        key = " ".join(cp.upper().split())
        inflow, outflow = _txn_inflow_outflow_paise(txn, active_filters.account_id)

        rel_group = "Friend / Peer"
        if bridge_group == "FAMILY":
            rel_group = "Family"
        elif cat_name == "Rent & Accommodation":
            rel_group = "Accommodation / Rent"
        elif bridge_group == "INVESTMENT":
            rel_group = "Brokerage / Investments"

        for kw, custom_grp in rule_group_by_kw.items():
            if kw in key.lower():
                rel_group = custom_grp
                break

        entry = cp_buckets.setdefault(
            key,
            {
                "display": cp.title() if cp.isupper() else cp,
                "group": rel_group,
                "keyword": f"*{key}*",
                "count": 0,
                "received": 0,
                "sent": 0,
            },
        )
        entry["count"] += 1
        entry["received"] += inflow
        entry["sent"] += outflow

    peer_rows: list[PeerCounterpartyRow] = []
    for data in cp_buckets.values():
        net = data["received"] - data["sent"]
        if net == 0:
            status = "Settled"
        elif net > 0:
            status = "Net Received"
        else:
            status = "Net Paid / Receivable"
        peer_rows.append(
            PeerCounterpartyRow(
                person_entity=data["display"],
                relationship_group=data["group"],
                matched_keyword=data["keyword"],
                txn_count=data["count"],
                received_paise=data["received"],
                sent_paise=data["sent"],
                net_paise=net,
                status=status,
                notes=f"{data['count']} transaction(s)",
            )
        )

    peer_rows.sort(key=lambda r: (r.received_paise + r.sent_paise), reverse=True)
    return category_rows, bridge_rows, peer_rows
