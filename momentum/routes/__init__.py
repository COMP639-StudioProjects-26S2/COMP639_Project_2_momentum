"""HTTP feature registration for the Momentum application factory."""

from importlib import import_module

# Keep registration in one place. Module names also identify the owning feature.
BLUEPRINT_MODULES = (
    "task_metrics",
    "auth",
    "profile",
    "rewards",
    "projects",
    "project_members",
    "project_time_entries",
    "project_tasks",
    "task_work_sessions",
    "reports",
    "subscription_purchase",
    "subscription_payments",
    "subscription_trial",
    "subscription_management",
    "achievement_definitions",
    "tracking_goals",
    "achievement_catalogue",
    "metrics",
    "labels",
    "timesheet_export",
    "subscription_plans",
    "time_entries",
)


def register_blueprints(app):
    """Register every feature once on the supplied Flask application."""
    for module_name in BLUEPRINT_MODULES:
        module = import_module(f".{module_name}", package=__name__)
        app.register_blueprint(module.bp)
