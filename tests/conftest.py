"""Shared pytest fixtures for Ledgerly unit and integration tests."""

from __future__ import annotations

import pytest

from app import create_app
from app.config import TestConfig
from app.extensions import db_session


@pytest.fixture()
def app(tmp_path):
    """Create an isolated Flask app backed by a temporary SQLite database."""
    db_file = tmp_path / "test_ledgerly.db"
    charts_dir = tmp_path / "charts"
    instance_dir = tmp_path / "instance"

    class IsolatedTestConfig(TestConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_file.as_posix()}"
        CHARTS_DIR = charts_dir
        INSTANCE_DIR = instance_dir
        ENV_FILE_PATH = tmp_path / ".env"

    application = create_app(IsolatedTestConfig)
    yield application


@pytest.fixture()
def session(app):
    """Provide an active SQLAlchemy session bound to the test app."""
    with app.app_context():
        yield db_session()


@pytest.fixture()
def client(app):
    """Provide a Flask test client."""
    return app.test_client()


@pytest.fixture()
def auth_client(client):
    """Provide an authenticated administrator test client."""
    resp = client.post(
        "/login",
        data={"user_id": "Admin", "password": "Admin"},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    return client
