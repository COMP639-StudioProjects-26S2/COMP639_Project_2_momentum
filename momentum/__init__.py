"""Momentum application factory and shared feature registration."""

import os

import psycopg2
from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, render_template, session, url_for


def create_app(test_config=None):
    """Create one extensible app containing the current feature blueprints."""
    load_dotenv()
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "local-development-only"),
        PROFILE_IMAGE_UPLOAD_DIR=os.path.join(app.instance_path, "profile_images"),
        PROFILE_IMAGE_MAX_BYTES=5 * 1024 * 1024,
        PROJECT_COVER_IMAGE_UPLOAD_DIR=os.path.join(
            app.instance_path, "project_cover_images"
        ),
        PROJECT_COVER_IMAGE_MAX_BYTES=5 * 1024 * 1024,
        OPENROUTER_API_KEY=os.environ.get("OPENROUTER_API_KEY", ""),
        OPENROUTER_API_URL=os.environ.get(
            "OPENROUTER_API_URL",
            "https://openrouter.ai/api/v1/chat/completions",
        ),
        OPENROUTER_MODEL=os.environ.get(
            "OPENROUTER_MODEL", "google/gemini-3.1-flash-lite"
        ),
        OPENROUTER_TIMEOUT=float(os.environ.get("OPENROUTER_TIMEOUT", "20")),
        APP_PUBLIC_URL=os.environ.get("APP_PUBLIC_URL", ""),
    )

    if test_config is not None:
        app.config.update(test_config)

    from .routes import register_blueprints

    register_blueprints(app)

    from .db import close_db
    from .subscription_state import (
        refresh_subscription_session,
        subscription_expiry_reminder,
    )

    @app.context_processor
    def expiry_reminder_context():
        from secrets import token_urlsafe

        reminder = subscription_expiry_reminder()
        if reminder and "subscription_reminder_token" not in session:
            session["subscription_reminder_token"] = token_urlsafe(32)
        return {"subscription_expiry_reminder": reminder}

    @app.before_request
    def refresh_subscription_indicator():
        refresh_subscription_session()

    app.teardown_appcontext(close_db)

    @app.get("/")
    def home():
        # A signed-in user starts with the work they can act on, rather than a
        # second welcome screen which only repeats the navigation link.
        if session.get("user_id") is not None:
            return redirect(url_for("projects.project_list"))
        return render_template("home.html")

    @app.get("/health")
    def health():
        return jsonify(status="ok")

    @app.errorhandler(403)
    def forbidden(_error):
        return render_template("errors/http_error.html", code=403), 403

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("errors/http_error.html", code=404), 404

    @app.errorhandler(psycopg2.Error)
    def database_error(_error):
        return render_template("errors/database_error.html"), 503

    return app
