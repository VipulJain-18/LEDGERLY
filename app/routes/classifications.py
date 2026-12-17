"""Transaction classification, personal accounting bridge, and peer settlement routes."""

from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy import select

from app.extensions import db_session, transaction_scope
from app.models import Account
from app.services.auth import get_current_user, login_required
from app.services.classifier import (
    CATEGORY_META,
    CustomRule,
    auto_classify_transactions,
    compute_classification_report,
    load_custom_rules,
    save_custom_rules,
)
from app.services.ledger import TransactionFilter

classifications_bp = Blueprint("classifications", __name__, url_prefix="/classifications")


def _parse_int_opt(raw: str | None) -> int | None:
    cleaned = (raw or "").strip()
    return int(cleaned) if cleaned.isdigit() else None


@classifications_bp.route("")
@login_required
def index():
    """Render classification summary, personal accounting bridge, peer ledger, and rules."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    filters = TransactionFilter(
        start_date=request.args.get("start_date", "").strip() or None,
        end_date=request.args.get("end_date", "").strip() or None,
        account_id=_parse_int_opt(request.args.get("account_id")),
        user_id=uid,
    )
    accounts = list(
        session.scalars(
            select(Account)
            .where(Account.user_id == uid, Account.is_active.is_(True))
            .order_by(Account.name)
        ).all()
    )
    category_rows, bridge_rows, peer_rows = compute_classification_report(
        session, filters, user_id=uid
    )
    custom_rules = load_custom_rules(session, user_id=uid)

    total_inflow = sum(r.inflow_paise for r in category_rows)
    total_outflow = sum(r.outflow_paise for r in category_rows)
    total_txns = sum(r.txn_count for r in category_rows)

    return render_template(
        "classifications/index.html",
        filters=filters,
        accounts=accounts,
        category_rows=category_rows,
        bridge_rows=bridge_rows,
        peer_rows=peer_rows,
        custom_rules=custom_rules,
        known_categories=sorted(CATEGORY_META.keys()),
        total_inflow=total_inflow,
        total_outflow=total_outflow,
        total_txns=total_txns,
    )


@classifications_bp.route("/run", methods=["POST"])
@login_required
def run_auto_classify():
    """Run rule-based auto-classification across existing ledger transactions."""
    overwrite = request.form.get("overwrite") == "1"
    holder_hint = request.form.get("account_holder_hint", "").strip()

    uid = get_current_user().id  # type: ignore[union-attr]
    with transaction_scope() as session:
        updated = auto_classify_transactions(
            session,
            overwrite_existing=overwrite,
            account_holder_hint=holder_hint,
            user_id=uid,
        )

    flash(f"Classification updated {updated} transaction(s).", "success")
    return redirect(url_for("classifications.index"))


@classifications_bp.route("/rules/add", methods=["POST"])
@login_required
def add_rule():
    """Add a custom keyword classification / counterparty rule."""
    keyword = request.form.get("keyword", "").strip()
    category_name = request.form.get("category_name", "").strip()
    sub_category = request.form.get("sub_category", "").strip()
    relationship_group = request.form.get("relationship_group", "").strip()

    if not keyword or not category_name:
        flash("Both Keyword and Category Name are required for a rule.", "danger")
        return redirect(url_for("classifications.index"))

    uid = get_current_user().id  # type: ignore[union-attr]
    with transaction_scope() as session:
        rules = load_custom_rules(session, user_id=uid)
        rules.insert(
            0,
            CustomRule(
                keyword=keyword,
                category_name=category_name,
                sub_category=sub_category,
                relationship_group=relationship_group,
            ),
        )
        save_custom_rules(session, rules, user_id=uid)

    flash(f"Rule added for '{keyword}' → {category_name}. Click 'Re-classify All' to apply to existing rows.", "success")
    return redirect(url_for("classifications.index"))


@classifications_bp.route("/rules/delete", methods=["POST"])
@login_required
def delete_rule():
    """Remove a custom classification rule by index."""
    raw_idx = request.form.get("rule_index", "").strip()
    if raw_idx.isdigit():
        idx = int(raw_idx)
        uid = get_current_user().id  # type: ignore[union-attr]
        with transaction_scope() as session:
            rules = load_custom_rules(session, user_id=uid)
            if 0 <= idx < len(rules):
                removed = rules.pop(idx)
                save_custom_rules(session, rules, user_id=uid)
                flash(f"Removed rule for '{removed.keyword}'.", "info")
    return redirect(url_for("classifications.index"))
