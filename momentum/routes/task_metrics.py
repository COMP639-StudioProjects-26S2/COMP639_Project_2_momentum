"""CMP2-47 integration and minimal standalone dependencies (43/44/46)."""

import psycopg2
from flask import (
    Blueprint,
    render_template,
    request,
    session,
    flash,
    redirect,
    url_for,
    abort,
)
from ..db import get_db
from ..metrics import (
    active_metrics,
    require_metric_access,
    own_metric,
    positive_value,
    estimate,
    task_target,
    save_actual,
)
from .projects import login_required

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


@bp.route("/metrics", methods=("GET", "POST"))
@login_required
def index():
    connection = get_db()
    result = None
    try:
        with connection.cursor() as cursor:
            if request.method == "POST":
                require_metric_access(cursor, session["user_id"])
                action = request.form.get("action")
                if action == "create":
                    name = request.form.get("name", "").strip()
                    unit = request.form.get("unit", "").strip()
                    if not name or len(name) > 100 or not unit or len(unit) > 40:
                        raise ValueError(
                            "Enter a Metric name (up to 100 characters) and unit (up to 40)."
                        )
                    cursor.execute(
                        "INSERT INTO metric_definitions(user_id,name,unit,description) VALUES (%s,%s,%s,%s)",
                        (
                            session["user_id"],
                            name,
                            unit,
                            request.form.get("description", "").strip() or None,
                        ),
                    )
                elif action == "record":
                    try:
                        entry_id = int(request.form.get("entry_id", ""))
                    except ValueError:
                        raise ValueError("Enter a valid Time Entry ID.")
                    cursor.execute(
                        "SELECT time_entry_id FROM time_entries WHERE time_entry_id=%s AND user_id=%s AND end_timestamp>start_timestamp FOR UPDATE",
                        (entry_id, session["user_id"]),
                    )
                    if not cursor.fetchone():
                        raise ValueError("Select your own completed Time Entry.")
                    save_actual(cursor, entry_id, request.form)
                    if not request.form.get("actual_metric_value", "").strip():
                        raise ValueError("Enter an actual value.")
                elif action == "estimate":
                    metric_id = own_metric(
                        cursor, session["user_id"], request.form.get("metric_id")
                    )
                    result = estimate(
                        cursor,
                        session["user_id"],
                        metric_id,
                        positive_value(request.form.get("target")),
                        request.form.get("history_mode", "latest_10"),
                    )
                else:
                    raise ValueError("Select a valid action.")
            cursor.execute(
                "SELECT metric_id,name,unit,archived_at FROM metric_definitions WHERE user_id=%s ORDER BY LOWER(name)",
                (session["user_id"],),
            )
            definitions = cursor.fetchall()
            cursor.execute("SELECT subscription_tier_at(%s)", (session["user_id"],))
            can_write = cursor.fetchone()[0] in {"trial", "premium"}
        connection.commit()
    except (ValueError, psycopg2.Error) as error:
        connection.rollback()
        flash(
            (
                str(error)
                if isinstance(error, ValueError)
                else "Metric data could not be saved. Names must be unique and each entry can record a Metric only once."
            ),
            "danger",
        )
        return redirect(url_for("task_metrics.index"))
    return render_template(
        "metrics/index.html",
        definitions=definitions,
        can_write=can_write,
        result=result,
    )
