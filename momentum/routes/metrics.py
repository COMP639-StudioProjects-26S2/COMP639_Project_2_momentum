"""Personal Metric management, history, and duration estimation."""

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

from ..ai_insights import AIInsightUnavailable, generate_metric_insight
from ..db import get_db
from .projects import accessible_project, login_required


bp = Blueprint("metrics", __name__, url_prefix="/metrics")
ACTIVE_METRIC_TIERS = {"trial", "premium"}
AI_MIN_HISTORY = 2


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


def validate_estimator_form(source):
    """Validate a Metric target and supported history range."""
    values = {
        "metric_id": source.get("metric_id", "").strip(),
        "target_quantity": source.get("target_quantity", "").strip(),
        "history_range": source.get("history_range", "latest10").strip(),
    }
    errors = []
    target_quantity = None

    if not values["metric_id"]:
        errors.append("Select a Metric.")
    else:
        try:
            int(values["metric_id"])
        except ValueError:
            errors.append("Select a valid Metric.")

    if not values["target_quantity"]:
        errors.append("Enter a target quantity.")
    else:
        try:
            target_quantity = Decimal(values["target_quantity"])
        except InvalidOperation:
            errors.append("Enter a valid positive target quantity.")
        else:
            if not target_quantity.is_finite() or target_quantity <= 0:
                errors.append("Target quantity must be greater than zero.")

    if values["history_range"] not in {"latest10", "all"}:
        errors.append("Select a valid history range.")

    return values, target_quantity, errors


def _duration_display(hours):
    """Render an estimated decimal-hour duration in useful clock units."""
    minutes = max(
        1,
        int((hours * Decimal("60")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
    )
    whole_hours, remaining_minutes = divmod(minutes, 60)
    if whole_hours and remaining_minutes:
        return f"{whole_hours} hr {remaining_minutes} min"
    if whole_hours:
        return f"{whole_hours} hr"
    return f"{remaining_minutes} min"


def calculate_duration_estimates(rows, target_quantity):
    """Use simple rate statistics to estimate a target's duration."""
    rates = []
    for row in rows:
        duration_hours = Decimal(str((row[2] - row[1]).total_seconds())) / Decimal("3600")
        quantity = Decimal(str(row[0]))
        if duration_hours > 0 and quantity > 0:
            rates.append(quantity / duration_hours)

    if not rates:
        return []

    if len(rates) == 1:
        estimate_hours = target_quantity / rates[0]
        return [
            {
                "label": "Estimate",
                "tone": "single",
                "hours": estimate_hours,
                "hours_text": _decimal_text(estimate_hours, 2),
                "duration_text": _duration_display(estimate_hours),
            }
        ]

    # Duration is target divided by rate: the fastest historical rate produces
    # the shortest (Best) estimate and the slowest produces the Worst estimate.
    rate_statistics = (
        ("Best", "best", max(rates)),
        ("Average", "average", sum(rates, Decimal("0")) / len(rates)),
        ("Worst", "worst", min(rates)),
    )
    estimates = []
    for label, tone, rate in rate_statistics:
        estimate_hours = target_quantity / rate
        estimates.append(
            {
                "label": label,
                "tone": tone,
                "hours": estimate_hours,
                "hours_text": _decimal_text(estimate_hours, 2),
                "duration_text": _duration_display(estimate_hours),
            }
        )
    return estimates


def _metric_history_rows(cursor, metric_id, user_id, history_range):
    """Load only the signed-in user's valid records for an estimate."""
    query = """
        SELECT value.value, te.start_timestamp, te.end_timestamp
        FROM time_entry_metric_values AS value
        INNER JOIN metric_definitions AS md
            ON md.metric_id = value.metric_id
        INNER JOIN time_entries AS te
            ON te.time_entry_id = value.time_entry_id
        WHERE value.metric_id = %s
          AND md.user_id = %s
          AND te.user_id = %s
          AND value.value > 0
          AND te.end_timestamp > te.start_timestamp
        ORDER BY te.start_timestamp DESC, te.time_entry_id DESC
    """
    if history_range == "latest10":
        query += " LIMIT 10"
    cursor.execute(query, (metric_id, user_id, user_id))
    return cursor.fetchall()


def build_estimate_result(history_rows, target_quantity, history_range):
    """Create one shared result used by the estimator and task insight."""
    estimates = calculate_duration_estimates(history_rows, target_quantity)
    return {
        "estimates": estimates,
        "chart": build_productivity_chart(history_rows),
        "sample_count": len(history_rows),
        "range_label": (
            "Latest 10 records" if history_range == "latest10" else "All available history"
        ),
        "target_quantity": _decimal_text(target_quantity),
        "insufficient": not estimates,
        "single_sample": len(estimates) == 1,
    }


def build_anonymised_insight_summary(result, history_rows, *, due_date=None):
    """Return only the statistics that the external AI service may receive."""
    rates = []
    for quantity, started_at, ended_at in reversed(history_rows):
        duration_hours = Decimal(str((ended_at - started_at).total_seconds())) / Decimal("3600")
        if duration_hours > 0 and Decimal(str(quantity)) > 0:
            rates.append(_decimal_text(Decimal(str(quantity)) / duration_hours, 2))

    # Construct a statistics-only object instead of passing database rows or
    # Metric metadata to the external AI provider.
    summary = {
        "target_quantity": result["target_quantity"],
        "history_scope": result["range_label"],
        "sample_count": result["sample_count"],
        "historical_rates_per_hour_oldest_to_newest": rates,
        "official_estimates": [
            {
                "case": estimate["label"],
                "hours": estimate["hours_text"],
                "display": estimate["duration_text"],
            }
            for estimate in result["estimates"]
        ],
    }
    if due_date is not None:
        summary["task_due_date"] = due_date.isoformat()
    return summary


def build_productivity_chart(rows):
    """Build restrained SVG chart coordinates from valid historical rates."""
    history = []
    for row in reversed(rows):
        duration_hours = Decimal(str((row[2] - row[1]).total_seconds())) / Decimal("3600")
        quantity = Decimal(str(row[0]))
        if duration_hours <= 0 or quantity <= 0:
            continue
        rate = quantity / duration_hours
        history.append(
            {
                "date": _history_date(row[1]),
                "rate": rate,
                "rate_text": _decimal_text(rate, 2),
            }
        )

    if not history:
        return None

    rates = [item["rate"] for item in history]
    minimum = min(rates)
    maximum = max(rates)
    span = maximum - minimum
    left, right, top, bottom = Decimal("90"), Decimal("860"), Decimal("34"), Decimal("235")

    for index, item in enumerate(history):
        if len(history) == 1:
            x_value = (left + right) / 2
        else:
            x_value = left + (right - left) * Decimal(index) / Decimal(len(history) - 1)
        # Equal rates have no vertical range; centre the line rather than divide
        # by zero while scaling chart coordinates.
        if span == 0:
            y_value = (top + bottom) / 2
        else:
            y_value = bottom - (item["rate"] - minimum) / span * (bottom - top)
        item["x"] = _decimal_text(x_value, 2)
        item["y"] = _decimal_text(y_value, 2)

    if span == 0:
        guides = [
            {
                "y": _decimal_text((top + bottom) / 2, 2),
                "rate": _decimal_text(maximum, 2),
            }
        ]
    else:
        middle = (minimum + maximum) / 2
        guides = [
            {"y": _decimal_text(top, 2), "rate": _decimal_text(maximum, 2)},
            {"y": _decimal_text((top + bottom) / 2, 2), "rate": _decimal_text(middle, 2)},
            {"y": _decimal_text(bottom, 2), "rate": _decimal_text(minimum, 2)},
        ]

    polyline = " ".join(f"{item['x']},{item['y']}" for item in history)
    area = (
        f"{history[0]['x']},{_decimal_text(bottom, 2)} "
        f"{polyline} "
        f"{history[-1]['x']},{_decimal_text(bottom, 2)}"
    )
    return {
        "points": history,
        "polyline": polyline,
        "area": area,
        "guides": guides,
        "first_date": history[0]["date"],
        "last_date": history[-1]["date"],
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


@bp.route("/estimate", methods=("GET", "POST"))
@login_required
def estimate():
    """Estimate future duration from the user's own Metric history."""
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
        "target_quantity": "",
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
        _require_metric_access(cursor, user_id)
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
