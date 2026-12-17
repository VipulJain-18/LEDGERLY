"""Default user, category, and settings seeding for first-time initialization."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from werkzeug.security import generate_password_hash

from app.models import AppSetting, Category, User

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


def ensure_admin_user(
    session: Session,
    admin_user_id: str = "Admin",
    admin_password: str = "Admin",
) -> User:
    """Return the existing admin/first user, or create the initial administrator."""
    user = session.scalar(select(User).order_by(User.is_admin.desc(), User.id.asc()).limit(1))
    if user is not None:
        return user

    clean_uid = (admin_user_id or "Admin").strip() or "Admin"
    user = User(
        user_id=clean_uid,
        display_name=clean_uid,
        password_hash=generate_password_hash(admin_password or "Admin"),
        is_admin=True,
        is_active=True,
    )
    session.add(user)
    session.flush()
    return user


def seed_user_defaults(session: Session, user_id: int) -> None:
    """Seed default categories and app settings for a specific user when missing."""
    category_count = (
        session.scalar(select(func.count(Category.id)).where(Category.user_id == user_id)) or 0
    )
    if category_count == 0:
        for name in DEFAULT_INCOME_CATEGORIES:
            session.add(
                Category(user_id=user_id, name=name, category_type="INCOME", is_active=True)
            )
        for name in DEFAULT_EXPENSE_CATEGORIES:
            session.add(
                Category(user_id=user_id, name=name, category_type="EXPENSE", is_active=True)
            )

    existing_keys = set(
        session.scalars(
            select(AppSetting.setting_key).where(AppSetting.user_id == user_id)
        ).all()
    )
    for key, value in DEFAULT_SETTINGS.items():
        if key not in existing_keys:
            session.add(AppSetting(user_id=user_id, setting_key=key, setting_value=value))


def seed_defaults(
    session: Session,
    admin_user_id: str = "Admin",
    admin_password: str = "Admin",
) -> User:
    """Ensure the primary user exists and has default categories and settings."""
    admin = ensure_admin_user(session, admin_user_id, admin_password)
    seed_user_defaults(session, admin.id)
    return admin
