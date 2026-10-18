"""Momentum application factory and shared feature registration."""

import os

import psycopg2
from flask import Flask, jsonify, redirect, render_template, session, url_for
from dotenv import load_dotenv
from .routes.subscription_plans import bp as subscription_plans_bp
from .routes.timesheet_export import bp as timesheet_export_bp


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

    from .routes.auth import bp as auth_bp
    from .routes.profile import bp as profile_bp
    from .routes.rewards import bp as rewards_bp
    from .routes.projects import bp as projects_bp
    from .routes.project_members import bp as project_members_bp
    from .routes.project_time_entries import bp as project_time_entries_bp
    from .routes.project_tasks import bp as project_tasks_bp
    from .routes.task_work_sessions import bp as task_work_sessions_bp
    from .routes.reports import bp as reports_bp
    from .routes.subscription_purchase import bp as subscription_purchase_bp
    from .routes.subscription_payments import bp as subscription_payments_bp
    from .routes.subscription_trial import bp as subscription_trial_bp
    from .routes.subscription_management import bp as subscription_management_bp
    from .routes.achievement_definitions import bp as achievement_definitions_bp

    from .routes.task_metrics import bp as task_metrics_bp

    app.register_blueprint(task_metrics_bp)
    from .routes.tracking_goals import bp as tracking_goals_bp
    from .routes.achievement_catalogue import bp as achievement_catalogue_bp
    from .routes.metrics import bp as metrics_bp
    from .routes.labels import bp as labels_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(profile_bp)
    app.register_blueprint(rewards_bp)
    app.register_blueprint(projects_bp)
    app.register_blueprint(project_members_bp)
    app.register_blueprint(project_time_entries_bp)
    app.register_blueprint(project_tasks_bp)
    app.register_blueprint(task_work_sessions_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(subscription_purchase_bp)
    app.register_blueprint(subscription_payments_bp)
    app.register_blueprint(subscription_trial_bp)
    app.register_blueprint(subscription_management_bp)
    app.register_blueprint(achievement_definitions_bp)
    app.register_blueprint(tracking_goals_bp)
    app.register_blueprint(achievement_catalogue_bp)
    app.register_blueprint(metrics_bp)
    app.register_blueprint(labels_bp)
    app.register_blueprint(timesheet_export_bp)
    app.register_blueprint(subscription_plans_bp)

    from .routes.time_entries import bp as time_entries_bp

    app.register_blueprint(time_entries_bp)

    from .db import close_db

    from .subscription_state import refresh_subscription_session, subscription_expiry_reminder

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
