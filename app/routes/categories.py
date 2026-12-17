"""Category and subcategory management routes."""

from __future__ import annotations

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.extensions import db_session, transaction_scope
from app.models import CATEGORY_TYPES, Category
from app.services.auth import get_current_user, login_required
from app.services.ledger import ValidationError, create_category, update_category

categories_bp = Blueprint("categories", __name__, url_prefix="/categories")


@categories_bp.route("", methods=["GET", "POST"])
@login_required
def list_categories():
    """List income/expense categories and handle new category creation."""
    uid = get_current_user().id  # type: ignore[union-attr]
    error: str | None = None
    if request.method == "POST":
        name = request.form.get("name", "")
        category_type = request.form.get("category_type", "EXPENSE")
        raw_parent = request.form.get("parent_id", "").strip()
        parent_id = int(raw_parent) if raw_parent.isdigit() else None
        try:
            with transaction_scope() as session:
                create_category(
                    session,
                    name=name,
                    category_type=category_type,
                    parent_id=parent_id,
                    is_active=True,
                    user_id=uid,
                )
            flash("Category added.", "success")
            return redirect(url_for("categories.list_categories"))
        except (ValueError, ValidationError) as exc:
            error = str(exc)

    session = db_session()
    categories = list(
        session.scalars(
            select(Category)
            .options(joinedload(Category.parent))
            .where(Category.user_id == uid)
            .order_by(Category.category_type, Category.is_active.desc(), Category.name)
        ).all()
    )
    income_categories = [c for c in categories if c.category_type == "INCOME"]
    expense_categories = [c for c in categories if c.category_type == "EXPENSE"]

    return render_template(
        "categories/list.html",
        income_categories=income_categories,
        expense_categories=expense_categories,
        all_categories=categories,
        category_types=CATEGORY_TYPES,
        error=error,
    )


@categories_bp.route("/<int:category_id>/edit", methods=["GET", "POST"])
@login_required
def edit_category(category_id: int):
    """Edit an existing category's name, parent, or active state."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    category = session.scalar(
        select(Category).where(Category.id == category_id, Category.user_id == uid)
    )
    if category is None:
        abort(404)

    error: str | None = None
    if request.method == "POST":
        name = request.form.get("name", "")
        raw_parent = request.form.get("parent_id", "").strip()
        parent_id = int(raw_parent) if raw_parent.isdigit() else None
        is_active = request.form.get("is_active") == "1"
        try:
            with transaction_scope() as tx_session:
                update_category(
                    tx_session,
                    category_id,
                    name=name,
                    parent_id=parent_id,
                    is_active=is_active,
                    user_id=uid,
                )
            flash("Category updated.", "success")
            return redirect(url_for("categories.list_categories"))
        except (ValueError, ValidationError) as exc:
            error = str(exc)

    same_type_parents = list(
        session.scalars(
            select(Category)
            .where(
                Category.user_id == uid,
                Category.category_type == category.category_type,
                Category.id != category.id,
            )
            .order_by(Category.name)
        ).all()
    )

    return render_template(
        "categories/edit.html",
        category=category,
        parent_options=same_type_parents,
        error=error,
    )
