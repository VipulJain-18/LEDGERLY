"""Default category and settings seeding for first-time initialization."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AppSetting, Category

DEFAULT_INCOME_CATEGORIES = (
    "Salary",
    "Freelance & Consulting",
    "Business Income",
    "Interest & Dividends",
    "Reimbursements",
    "Other Income",
)

DEFAULT_EXPENSE_CATEGORIES = (
    "Housing & Rent",
    "Groceries",
    "Utilities & Bills",
    "Dining & Food",
    "Transport & Fuel",
    "Healthcare & Medical",
    "Insurance",
    "Shopping & Personal",
    "Subscriptions & Software",
    "Travel & Holidays",
    "Education",
    "Gifts & Donations",
    "Miscellaneous",
)

DEFAULT_SETTINGS = {
    "currency": "INR",
    "projection_annual_return_percent": "0",
    "projection_months": "60",
    "dashboard_default_period": "12 months",
}


def seed_defaults(session: Session) -> None:
    """Seed default categories and app settings only when missing."""
    category_count = session.scalar(select(func.count(Category.id))) or 0
    if category_count == 0:
        for name in DEFAULT_INCOME_CATEGORIES:
            session.add(Category(name=name, category_type="INCOME", is_active=True))
        for name in DEFAULT_EXPENSE_CATEGORIES:
            session.add(Category(name=name, category_type="EXPENSE", is_active=True))

    existing_keys = set(session.scalars(select(AppSetting.setting_key)).all())
    for key, value in DEFAULT_SETTINGS.items():
        if key not in existing_keys:
            session.add(AppSetting(setting_key=key, setting_value=value))
