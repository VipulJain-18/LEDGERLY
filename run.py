"""Entry point for running Ledgerly locally or via Gunicorn."""

from __future__ import annotations

import os

from app import create_app

app = create_app()

if __name__ == "__main__":
    debug_mode = os.getenv("FLASK_ENV", "development").lower() == "development"
    host = os.getenv("FLASK_RUN_HOST", "0.0.0.0")
    port = int(os.getenv("FLASK_RUN_PORT", "5000"))
    app.run(host=host, port=port, debug=debug_mode, use_reloader=False)
