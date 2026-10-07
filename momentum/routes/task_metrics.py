"""Template integration for CMP2-47 task Metric targets."""

from flask import Blueprint, session
from ..db import get_db
from ..metrics import active_metrics, estimate, task_target

bp = Blueprint("task_metrics", __name__)


@bp.app_context_processor
def task_metric_context():
    # Queries are lazy: unrelated Project 1 pages need no Metrics tables.
    cache = {}

    def allowed():
        with get_db().cursor() as cursor:
            cursor.execute("SELECT subscription_tier_at(%s)", (session["user_id"],))
            row = cursor.fetchone()
            return bool(row and row[0] in {"trial", "premium"})

    def choices():
        if "choices" not in cache:
            with get_db().cursor() as cursor:
                cache["choices"] = active_metrics(cursor, session["user_id"])
        return cache["choices"]

    def target(task_id):
        with get_db().cursor() as cursor:
            data = task_target(cursor, task_id)
            if data:
                cursor.execute(
                    "SELECT subscription_tier_at(%s),subscription_tier_at(%s)",
                    (session["user_id"], data["estimate_user_id"]),
                )
                tiers = cursor.fetchone()
                if tiers and all(t in {"trial", "premium"} for t in tiers):
                    data["estimate"] = estimate(
                        cursor,
                        data["estimate_user_id"],
                        data["metric_id"],
                        data["target_value"],
                        data["history_mode"],
                    )
                else:
                    data["estimate"] = {
                        "count": 0,
                        "message": "Metric target retained. Renew access to calculate estimates.",
                    }
            return data

    return dict(
        metric_choices=choices, task_metric_target=target, metric_edit_allowed=allowed
    )
