"""Flask application factory for Ledgerly."""

from __future__ import annotations

from datetime import date

from dotenv import load_dotenv
from flask import Flask, render_template

from app.config import Config
from app.extensions import csrf, ensure_schema, init_db, transaction_scope
from app.services.auth import is_default_credentials_active
from app.services.money import format_inr, paise_to_rupees
from app.services.seed import seed_defaults


def create_app(config_class: type[Config] = Config) -> Flask:
    """Create and configure the Ledgerly Flask application."""
    load_dotenv()

    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_class)

    app.config["CHARTS_DIR"].mkdir(parents=True, exist_ok=True)
    app.config["INSTANCE_DIR"].mkdir(parents=True, exist_ok=True)

    csrf.init_app(app)
    engine = init_db(app)
    ensure_schema(engine, app.config.get("SCHEMA_PATH"))

    with app.app_context():
        with transaction_scope() as session:
            seed_defaults(session)

    # Template helpers & globals
    app.jinja_env.filters["inr"] = format_inr
    app.jinja_env.filters["rupees"] = paise_to_rupees

    @app.context_processor
    def inject_globals():
        return {
            "default_creds_active": is_default_credentials_active(app),
            "current_year": date.today().year,
        }

    # Register blueprints
    from app.routes.accounts import accounts_bp
    from app.routes.categories import categories_bp
    from app.routes.classifications import classifications_bp
    from app.routes.dashboard import dashboard_bp
    from app.routes.exports import exports_bp
    from app.routes.imports import imports_bp
    from app.routes.investments import investments_bp
    from app.routes.login import login_bp
    from app.routes.transactions import transactions_bp

    app.register_blueprint(login_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(accounts_bp)
    app.register_blueprint(categories_bp)
    app.register_blueprint(classifications_bp)
    app.register_blueprint(transactions_bp)
    app.register_blueprint(investments_bp)
    app.register_blueprint(imports_bp)
    app.register_blueprint(exports_bp)

    @app.errorhandler(400)
    def bad_request(error):
        return render_template("errors/error.html", code=400, title="Bad Request", message=str(error)), 400

    @app.errorhandler(404)
    def not_found(error):
        return render_template("errors/error.html", code=404, title="Page Not Found", message="The requested page could not be found."), 404

    @app.errorhandler(413)
    def file_too_large(_error):
        return render_template("errors/error.html", code=413, title="File Too Large", message="Uploaded files must be 10 MB or smaller."), 413

    @app.errorhandler(500)
    def server_error(_error):
        return render_template("errors/error.html", code=500, title="Server Error", message="An unexpected error occurred while processing your request."), 500

    return app
