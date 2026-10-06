"""CMP2-43 personal Metric definition management."""

import psycopg2
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo
from flask import (
    abort,
    Blueprint,
    flash,
    has_request_context,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from ..db import get_db
from .projects import login_required


bp = Blueprint("metrics", __name__, url_prefix="/metrics")
ACTIVE_METRIC_TIERS = {"trial", "premium"}


def _decimal_text(value, decimal_places=None):
    """Format database NUMERIC values consistently for Metric pages."""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return str(value)
    if decimal_places is not None:
        quantum = Decimal("1").scaleb(-decimal_places)
        return format(number.quantize(quantum, rounding=ROUND_HALF_UP), "f")
    rendered = format(number, "f")
    return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered


def _history_date(value):
    """Display a Time Entry date in the signed-in user's timezone."""
    try:
        timezone_name = (
            session.get("timezone", "Pacific/Auckland")
            if has_request_context()
            else "Pacific/Auckland"
        )
        timezone = ZoneInfo(timezone_name)
    except (KeyError, TypeError, ValueError):
        timezone = ZoneInfo("Pacific/Auckland")
    if getattr(value, "tzinfo", None) is not None:
        value = value.astimezone(timezone)
    return value.strftime("%d %b %Y")


def history_entry_from_row(row, unit):
    """Calculate one live productivity result from a Time Entry row."""
    duration_hours = Decimal(str((row[2] - row[1]).total_seconds())) / Decimal("3600")
    quantity = Decimal(str(row[6]))
    rate = quantity / duration_hours
    return {
        "time_entry_id": row[0],
        "date": _history_date(row[1]),
        "project_id": row[3],
        "project_name": row[4],
        "activity": row[5],
        "quantity": _decimal_text(quantity),
        "duration_hours": _decimal_text(duration_hours, 2),
        "rate": _decimal_text(rate, 2),
        "unit": unit,
        "quantity_decimal": quantity,
        "duration_decimal": duration_hours,
    }


def validate_metric_form(source):
    """Return normalized Metric fields and clear validation errors."""
    values = {
        "name": source.get("name", "").strip(),
        "unit": source.get("unit", "").strip(),
        "description": source.get("description", "").strip(),
    }
    errors = []

    if not values["name"]:
        errors.append("Metric name is required.")
    elif len(values["name"]) > 100:
        errors.append("Metric name must be 100 characters or fewer.")

    if not values["unit"]:
        errors.append("Unit is required.")
    elif len(values["unit"]) > 40:
        errors.append("Unit must be 40 characters or fewer.")

    if len(values["description"]) > 1000:
        errors.append("Description must be 1,000 characters or fewer.")

    return values, errors


def metric_from_row(row):
    """Convert the shared Metric query row into presentation fields."""
    return {
        "metric_id": row[0],
        "name": row[1],
        "unit": row[2],
        "description": row[3],
        "archived_at": row[4],
        "is_used": row[5],
    }


def _has_metric_access(cursor, user_id):
    cursor.execute("SELECT subscription_tier_at(%s)", (user_id,))
    row = cursor.fetchone()
    return bool(row and row[0] in ACTIVE_METRIC_TIERS)


def _metric_for_user(cursor, metric_id, user_id):
    """Fetch one Metric without revealing whether another user owns its id."""
    cursor.execute(
        """
        SELECT md.metric_id, md.name, md.unit, md.description, md.archived_at,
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
        WHERE md.metric_id = %s AND md.user_id = %s
        """,
        (metric_id, user_id),
    )
    row = cursor.fetchone()
    return metric_from_row(row) if row is not None else None


def _require_metric_access(cursor, user_id):
    """Recheck the current database tier at every management boundary."""
    if not _has_metric_access(cursor, user_id):
        abort(403)


@bp.get("")
@bp.get("/")
@login_required
def index():
    """List the signed-in user's active and archived Metrics."""
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        has_access = _has_metric_access(cursor, user_id)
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
        archived_metrics=[metric for metric in metrics if metric["archived_at"] is not None],
        feature_locked=not has_access,
    )


@bp.get("/history")
@login_required
def history():
    """Show live productivity history for one Metric owned by the user."""
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        _require_metric_access(cursor, user_id)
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

    entries = [
        history_entry_from_row(row, selected_metric["unit"])
        for row in rows
    ]
    total_quantity = sum(
        (entry["quantity_decimal"] for entry in entries), Decimal("0")
    )
    total_hours = sum(
        (entry["duration_decimal"] for entry in entries), Decimal("0")
    )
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
                _decimal_text(overall_rate, 2)
                if overall_rate is not None
                else None
            ),
        },
    )


@bp.route("/new", methods=("GET", "POST"))
@login_required
def create():
    """Create a Metric owned by the signed-in Trial or Premium user."""
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        _require_metric_access(cursor, user_id)

    form = {"name": "", "unit": "", "description": ""}
    errors = []
    if request.method == "POST":
        form, errors = validate_metric_form(request.form)
        if not errors:
            try:
                with connection.cursor() as cursor:
                    _require_metric_access(cursor, user_id)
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
        _require_metric_access(cursor, user_id)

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
                    _require_metric_access(cursor, user_id)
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
        _require_metric_access(cursor, user_id)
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
        _require_metric_access(cursor, user_id)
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
