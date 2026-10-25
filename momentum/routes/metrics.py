"""Personal Metric management, history, and duration estimation."""

from decimal import Decimal

import psycopg2
from flask import (
    Blueprint,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from ..ai_insights import AIInsightUnavailable, generate_metric_insight
from ..auth import login_required
from ..db import get_db
from ..project_access import accessible_project
from ..repositories.metrics import _metric_for_user, _metric_history_rows
from ..services.metric_analysis import (
    _decimal_text,
    build_anonymised_insight_summary,
    build_estimate_result,
    history_entry_from_row,
    metric_from_row,
    validate_estimator_form,
    validate_metric_form,
)
from ..subscription_state import has_premium_access, require_premium_access

bp = Blueprint("metrics", __name__, url_prefix="/metrics")
AI_MIN_HISTORY = 2


@bp.get("")
@bp.get("/")
@login_required
def index():
    """List the signed-in user's active and archived Metrics."""
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        has_access = has_premium_access(cursor, user_id)
        cursor.execute(
            """
            SELECT md.metric_id, md.name, md.unit, md.description,
                   md.archived_at,
                   EXISTS (
                       SELECT 1
                       FROM time_entry_metric_values AS value
                       WHERE value.metric_id = md.metric_id
                   ) OR EXISTS (
                       SELECT 1
                       FROM todo_task_metric_targets AS target
                       WHERE target.metric_id = md.metric_id
                   ) AS is_used
            FROM metric_definitions AS md
            WHERE md.user_id = %s
            ORDER BY (md.archived_at IS NOT NULL), LOWER(md.name), md.metric_id
            """,
            (user_id,),
        )
        metrics = [metric_from_row(row) for row in cursor.fetchall()]

    return render_template(
        "metrics/index.html",
        active_metrics=[metric for metric in metrics if metric["archived_at"] is None],
        archived_metrics=[
            metric for metric in metrics if metric["archived_at"] is not None
        ],
        feature_locked=not has_access,
    )


@bp.get("/history")
@login_required
def history():
    """Show live productivity history for one Metric owned by the user."""
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        require_premium_access(cursor, user_id)
        cursor.execute(
            """
            SELECT md.metric_id, md.name, md.unit, md.description,
                   md.archived_at,
                   EXISTS (
                       SELECT 1
                       FROM time_entry_metric_values AS value
                       WHERE value.metric_id = md.metric_id
                   ) AS is_used
            FROM metric_definitions AS md
            WHERE md.user_id = %s
            ORDER BY (md.archived_at IS NOT NULL), LOWER(md.name), md.metric_id
            """,
            (user_id,),
        )
        metrics = [metric_from_row(row) for row in cursor.fetchall()]

        requested_metric_id = request.args.get("metric_id", type=int)
        selected_metric = None
        if requested_metric_id is not None:
            selected_metric = next(
                (
                    metric
                    for metric in metrics
                    if metric["metric_id"] == requested_metric_id
                ),
                None,
            )
            if selected_metric is None:
                abort(404)
        elif metrics:
            selected_metric = metrics[0]

        rows = []
        if selected_metric is not None:
            cursor.execute(
                """
                SELECT
                    te.time_entry_id,
                    te.start_timestamp,
                    te.end_timestamp,
                    p.project_id,
                    p.name,
                    te.activity,
                    value.value
                FROM time_entry_metric_values AS value
                INNER JOIN metric_definitions AS md
                    ON md.metric_id = value.metric_id
                INNER JOIN time_entries AS te
                    ON te.time_entry_id = value.time_entry_id
                INNER JOIN projects AS p ON p.project_id = te.project_id
                WHERE value.metric_id = %s
                  AND md.user_id = %s
                  AND te.user_id = %s
                  AND te.end_timestamp > te.start_timestamp
                ORDER BY te.start_timestamp DESC, te.time_entry_id DESC
                """,
                (selected_metric["metric_id"], user_id, user_id),
            )
            rows = cursor.fetchall()

    entries = [history_entry_from_row(row, selected_metric["unit"]) for row in rows]
    total_quantity = sum((entry["quantity_decimal"] for entry in entries), Decimal("0"))
    total_hours = sum((entry["duration_decimal"] for entry in entries), Decimal("0"))
    overall_rate = total_quantity / total_hours if total_hours > 0 else None

    return render_template(
        "metrics/history.html",
        metrics=metrics,
        selected_metric=selected_metric,
        entries=entries,
        summary={
            "entry_count": len(entries),
            "total_quantity": _decimal_text(total_quantity),
            "total_hours": _decimal_text(total_hours, 2),
            "overall_rate": (
                _decimal_text(overall_rate, 2) if overall_rate is not None else None
            ),
        },
    )


@bp.route("/estimate", methods=("GET", "POST"))
@login_required
def estimate():
    """Estimate future duration from the user's own Metric history."""
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        require_premium_access(cursor, user_id)
        cursor.execute(
            """
            SELECT md.metric_id, md.name, md.unit, md.description,
                   md.archived_at,
                   EXISTS (
                       SELECT 1
                       FROM time_entry_metric_values AS value
                       WHERE value.metric_id = md.metric_id
                   ) AS is_used
            FROM metric_definitions AS md
            WHERE md.user_id = %s
            ORDER BY (md.archived_at IS NOT NULL), LOWER(md.name), md.metric_id
            """,
            (user_id,),
        )
        metrics = [metric_from_row(row) for row in cursor.fetchall()]

    requested_metric_id = request.args.get("metric_id", type=int)
    if "metric_id" in request.args and requested_metric_id is None:
        abort(404)
    selected_metric = None
    if requested_metric_id is not None:
        selected_metric = next(
            (
                metric
                for metric in metrics
                if metric["metric_id"] == requested_metric_id
            ),
            None,
        )
        if selected_metric is None:
            abort(404)
    elif metrics:
        selected_metric = metrics[0]

    form = {
        "metric_id": str(selected_metric["metric_id"]) if selected_metric else "",
        "target_quantity": "1",
        "history_range": "latest10",
    }
    errors = []
    result = None
    ai_insight = None
    ai_message = None

    if request.method == "POST":
        form, target_quantity, errors = validate_estimator_form(request.form)
        if not errors:
            metric_id = int(form["metric_id"])
            selected_metric = next(
                (metric for metric in metrics if metric["metric_id"] == metric_id),
                None,
            )
            if selected_metric is None:
                abort(404)

            with connection.cursor() as cursor:
                history_rows = _metric_history_rows(
                    cursor, metric_id, user_id, form["history_range"]
                )

            result = build_estimate_result(
                history_rows, target_quantity, form["history_range"]
            )
            if request.form.get("action") == "ai_insight":
                if len(history_rows) < AI_MIN_HISTORY:
                    ai_message = (
                        "Record at least two valid results before generating an AI insight. "
                        "Your statistical estimate remains available."
                    )
                else:
                    summary = build_anonymised_insight_summary(result, history_rows)
                    try:
                        ai_insight = generate_metric_insight("estimate", summary)
                    except AIInsightUnavailable as error:
                        ai_message = str(error)

    return render_template(
        "metrics/estimate.html",
        metrics=metrics,
        selected_metric=selected_metric,
        form=form,
        errors=errors,
        result=result,
        ai_insight=ai_insight,
        ai_message=ai_message,
    ), 400 if errors else 200


@bp.route(
    "/projects/<int:project_id>/tasks/<int:task_id>/insight",
    methods=("GET", "POST"),
)
@login_required
def task_insight(project_id, task_id):
    """Explain a task estimate without sending task text or identity data."""
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        require_premium_access(cursor, user_id)
        project = accessible_project(cursor, project_id)
        if project is None:
            abort(403)
        cursor.execute(
            """
            SELECT task.title, task.due_date,
                   target.metric_id, target.target_value,
                   target.estimate_user_id, target.history_mode,
                   metric.name, metric.unit, metric.user_id
            FROM todo_tasks AS task
            INNER JOIN todo_task_metric_targets AS target
                ON target.task_id = task.task_id
            INNER JOIN metric_definitions AS metric
                ON metric.metric_id = target.metric_id
            WHERE task.task_id = %s
              AND task.project_id = %s
              AND task.deleted_at IS NULL
            """,
            (task_id, project_id),
        )
        row = cursor.fetchone()
        if row is None:
            abort(404)
        if row[4] != user_id or row[8] != user_id:
            abort(403)

        metric = {"metric_id": row[2], "name": row[6], "unit": row[7]}
        history_range = "latest10" if row[5] == "latest_10" else "all"
        history_rows = _metric_history_rows(cursor, row[2], user_id, history_range)

    result = build_estimate_result(history_rows, Decimal(str(row[3])), history_range)
    ai_insight = None
    ai_message = None
    if request.method == "POST":
        if len(history_rows) < AI_MIN_HISTORY:
            ai_message = (
                "Record at least two valid results before generating planning advice. "
                "Your statistical estimate remains available."
            )
        else:
            summary = build_anonymised_insight_summary(
                result, history_rows, due_date=row[1]
            )
            try:
                ai_insight = generate_metric_insight("task", summary)
            except AIInsightUnavailable as error:
                ai_message = str(error)

    return render_template(
        "metrics/task_insight.html",
        project=project,
        task={"task_id": task_id, "title": row[0], "due_date": row[1]},
        metric=metric,
        result=result,
        ai_insight=ai_insight,
        ai_message=ai_message,
        ai_min_history=AI_MIN_HISTORY,
    )


@bp.route("/new", methods=("GET", "POST"))
@login_required
def create():
    """Create a Metric owned by the signed-in Trial or Premium user."""
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        require_premium_access(cursor, user_id)

    form = {"name": "", "unit": "", "description": ""}
    errors = []
    if request.method == "POST":
        form, errors = validate_metric_form(request.form)
        if not errors:
            try:
                with connection.cursor() as cursor:
                    require_premium_access(cursor, user_id)
                    cursor.execute(
                        """
                        INSERT INTO metric_definitions
                            (user_id, name, unit, description)
                        VALUES (%s, %s, %s, NULLIF(%s, ''))
                        """,
                        (user_id, form["name"], form["unit"], form["description"]),
                    )
                connection.commit()
            except psycopg2.IntegrityError:
                connection.rollback()
                errors.append("You already have a Metric with that name.")
            else:
                flash("Metric created.", "success")
                return redirect(url_for("metrics.index"))

    return render_template(
        "metrics/form.html",
        form=form,
        errors=errors,
        metric=None,
    ), 400 if errors else 200


@bp.route("/<int:metric_id>/edit", methods=("GET", "POST"))
@login_required
def edit(metric_id):
    """Edit one active Metric owned by the signed-in user."""
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        metric = _metric_for_user(cursor, metric_id, user_id)
        if metric is None:
            abort(404)
        require_premium_access(cursor, user_id)

    if metric["archived_at"] is not None:
        abort(404)

    form = {
        "name": metric["name"],
        "unit": metric["unit"],
        "description": metric["description"] or "",
    }
    errors = []
    if request.method == "POST":
        form, errors = validate_metric_form(request.form)
        if not errors:
            try:
                with connection.cursor() as cursor:
                    require_premium_access(cursor, user_id)
                    cursor.execute(
                        """
                        UPDATE metric_definitions
                        SET name = %s, unit = %s, description = NULLIF(%s, '')
                        WHERE metric_id = %s AND user_id = %s
                          AND archived_at IS NULL
                        """,
                        (
                            form["name"],
                            form["unit"],
                            form["description"],
                            metric_id,
                            user_id,
                        ),
                    )
                    if cursor.rowcount != 1:
                        abort(404)
                connection.commit()
            except psycopg2.IntegrityError:
                connection.rollback()
                errors.append("You already have a Metric with that name.")
            else:
                flash("Metric updated.", "success")
                return redirect(url_for("metrics.index"))

    return render_template(
        "metrics/form.html",
        form=form,
        errors=errors,
        metric=metric,
    ), 400 if errors else 200


@bp.post("/<int:metric_id>/archive")
@login_required
def archive(metric_id):
    """Archive one active Metric while preserving every historical reference."""
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        metric = _metric_for_user(cursor, metric_id, user_id)
        if metric is None:
            abort(404)
        require_premium_access(cursor, user_id)
        cursor.execute(
            """
            UPDATE metric_definitions
            SET archived_at = CURRENT_TIMESTAMP
            WHERE metric_id = %s AND user_id = %s AND archived_at IS NULL
            """,
            (metric_id, user_id),
        )
    connection.commit()
    flash("Metric archived. Its historical records remain available.", "success")
    return redirect(url_for("metrics.index"))


@bp.post("/<int:metric_id>/remove")
@login_required
def remove(metric_id):
    """Delete an unused Metric or archive one that historical data references."""
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        metric = _metric_for_user(cursor, metric_id, user_id)
        if metric is None:
            abort(404)
        require_premium_access(cursor, user_id)
        if metric["is_used"]:
            cursor.execute(
                """
                UPDATE metric_definitions
                SET archived_at = CURRENT_TIMESTAMP
                WHERE metric_id = %s AND user_id = %s AND archived_at IS NULL
                """,
                (metric_id, user_id),
            )
            message = "Metric archived because it is used by historical records."
        else:
            cursor.execute(
                "DELETE FROM metric_definitions WHERE metric_id = %s AND user_id = %s",
                (metric_id, user_id),
            )
            message = "Unused Metric deleted."
    connection.commit()
    flash(message, "success")
    return redirect(url_for("metrics.index"))
