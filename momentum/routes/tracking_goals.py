"""Private tracking-goal settings and live progress."""

from datetime import timedelta
from decimal import Decimal, InvalidOperation

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from ..db import get_db
from .projects import login_required


bp = Blueprint("tracking_goals", __name__, url_prefix="/goals")

GOAL_TYPES = {
    "daily": {"label": "Daily", "maximum_hours": Decimal("24")},
    "weekly": {"label": "Weekly", "maximum_hours": Decimal("168")},
}
MINIMUM_HOURS = Decimal("0.25")


def _hours_text(target_minutes):
    hours = Decimal(target_minutes) / 60
    return str(int(hours)) if hours == hours.to_integral_value() else str(hours.normalize())


def goal_form(source, current_goals=None):
    """Return normalized goal choices, minute values, and validation errors."""
    values = {}
    errors = []
    current_goals = current_goals or {}

    for goal_type, settings in GOAL_TYPES.items():
        enabled_key = f"{goal_type}_enabled"
        hours_key = f"{goal_type}_hours"
        enabled = source.get(enabled_key) == "on"
        default_hours = (
            _hours_text(current_goals[goal_type]["target_minutes"])
            if goal_type in current_goals
            else ""
        )
        hours_text = source.get(hours_key, default_hours).strip()
        target_minutes = None

        if enabled:
            try:
                hours = Decimal(hours_text)
                minutes = hours * 60
                if (
                    hours < MINIMUM_HOURS
                    or hours > settings["maximum_hours"]
                    or minutes != minutes.to_integral_value()
                ):
                    raise InvalidOperation
                target_minutes = int(minutes)
            except (InvalidOperation, ValueError):
                errors.append(
                    f'{settings["label"]} goal must be between '
                    f'{_hours_text(MINIMUM_HOURS * 60)} and '
                    f'{_hours_text(settings["maximum_hours"] * 60)} hours, '
                    "in whole minutes."
                )

        values[goal_type] = {
            "enabled": enabled,
            "hours": hours_text,
            "target_minutes": target_minutes,
        }

    return values, errors


def _current_goals(cursor, user_id):
    cursor.execute(
        """
        SELECT goal_id, goal_type, target_minutes
        FROM user_goals
        WHERE user_id = %s AND is_active
        ORDER BY goal_type
        """,
        (user_id,),
    )
    return {
        row[1]: {"goal_id": row[0], "target_minutes": row[2]}
        for row in cursor.fetchall()
    }


def _has_goal_access(cursor, user_id):
    cursor.execute("SELECT subscription_tier_at(%s)", (user_id,))
    row = cursor.fetchone()
    return bool(row and row[0] in {"trial", "premium"})


def _minutes_text(minutes):
    """Format a minute total without losing partial hours."""
    minutes = max(0, int(round(minutes or 0)))
    hours, remainder = divmod(minutes, 60)
    if hours and remainder:
        return f"{hours}h {remainder}m"
    if hours:
        return f"{hours}h"
    return f"{remainder}m"


def progress_item(row):
    """Convert one goal aggregate into presentation values."""
    goal_id, goal_type, target_minutes, period_start, period_end, tracked = row
    tracked_minutes = max(0, int(round(tracked or 0)))
    remaining_minutes = max(0, target_minutes - tracked_minutes)
    percentage = min(100, int((tracked_minutes / target_minutes) * 100))
    return {
        "goal_id": goal_id,
        "goal_type": goal_type,
        "label": GOAL_TYPES[goal_type]["label"],
        "target_minutes": target_minutes,
        "tracked_minutes": tracked_minutes,
        "remaining_minutes": remaining_minutes,
        "target_text": _minutes_text(target_minutes),
        "tracked_text": _minutes_text(tracked_minutes),
        "remaining_text": _minutes_text(remaining_minutes),
        "percentage": percentage,
        "is_complete": tracked_minutes >= target_minutes,
        "period_start": period_start,
        "period_end": period_end,
        "period_display_end": period_end - timedelta(days=1),
    }


def _goal_progress(cursor, user_id):
    """Calculate current daily/weekly progress from eligible entries."""
    cursor.execute(
        """
        WITH account AS (
            SELECT user_id, timezone,
                   (CURRENT_TIMESTAMP AT TIME ZONE timezone)::DATE AS local_today
            FROM users
            WHERE user_id = %s
        ),
        periods AS (
            SELECT g.goal_id, g.goal_type, g.target_minutes, a.timezone,
                   CASE WHEN g.goal_type = 'daily' THEN a.local_today
                        ELSE DATE_TRUNC('week', a.local_today::TIMESTAMP)::DATE
                   END AS period_start,
                   CASE WHEN g.goal_type = 'daily' THEN a.local_today + 1
                        ELSE DATE_TRUNC('week', a.local_today::TIMESTAMP)::DATE + 7
                   END AS period_end
            FROM user_goals AS g
            INNER JOIN account AS a ON a.user_id = g.user_id
            WHERE g.user_id = %s AND g.is_active
        )
        SELECT p.goal_id, p.goal_type, p.target_minutes,
               p.period_start, p.period_end,
               COALESCE(SUM(
                   EXTRACT(EPOCH FROM (
                       LEAST(te.end_timestamp, p.period_end::TIMESTAMP AT TIME ZONE p.timezone)
                       - GREATEST(te.start_timestamp, p.period_start::TIMESTAMP AT TIME ZONE p.timezone)
                   )) / 60
               ), 0) AS tracked_minutes
        FROM periods AS p
        LEFT JOIN time_entries AS te
          ON te.user_id = %s
         AND te.end_timestamp IS NOT NULL
         AND te.end_timestamp > te.start_timestamp
         AND te.start_timestamp < p.period_end::TIMESTAMP AT TIME ZONE p.timezone
         AND te.end_timestamp > p.period_start::TIMESTAMP AT TIME ZONE p.timezone
         AND NOT EXISTS (
             SELECT 1
             FROM time_entries AS overlapping
             WHERE overlapping.user_id = te.user_id
               AND overlapping.time_entry_id <> te.time_entry_id
               AND overlapping.end_timestamp IS NOT NULL
               AND overlapping.start_timestamp < te.end_timestamp
               AND overlapping.end_timestamp > te.start_timestamp
         )
        GROUP BY p.goal_id, p.goal_type, p.target_minutes,
                 p.period_start, p.period_end
        ORDER BY CASE p.goal_type WHEN 'daily' THEN 1 ELSE 2 END
        """,
        (user_id, user_id, user_id),
    )
    return [progress_item(row) for row in cursor.fetchall()]


@bp.get("/progress")
@login_required
def progress():
    """Show live progress toward the signed-in user's active goals."""
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        has_access = _has_goal_access(cursor, user_id)
        goals = _goal_progress(cursor, user_id) if has_access else []

    return render_template(
        "goals/progress.html",
        feature_locked=not has_access,
        goals=goals,
    )


@bp.route("/settings", methods=("GET", "POST"))
@login_required
def settings():
    """Create, edit, or deactivate the signed-in user's own goals."""
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        has_access = _has_goal_access(cursor, user_id)
        current_goals = _current_goals(cursor, user_id)

    if not has_access:
        if request.method == "POST":
            abort(403)
        return render_template(
            "goals/settings.html",
            feature_locked=True,
            form={},
            errors=[],
            has_existing_goals=bool(current_goals),
        )

    if request.method == "GET":
        form = {
            goal_type: {
                "enabled": goal_type in current_goals,
                "hours": (
                    _hours_text(current_goals[goal_type]["target_minutes"])
                    if goal_type in current_goals
                    else ""
                ),
            }
            for goal_type in GOAL_TYPES
        }
        return render_template(
            "goals/settings.html",
            feature_locked=False,
            form=form,
            errors=[],
            has_existing_goals=bool(current_goals),
        )

    form, errors = goal_form(request.form, current_goals)
    if not current_goals and not any(value["enabled"] for value in form.values()):
        errors.append("Choose a daily goal, a weekly goal, or both.")
    if errors:
        return (
            render_template(
                "goals/settings.html",
                feature_locked=False,
                form=form,
                errors=errors,
                has_existing_goals=bool(current_goals),
            ),
            400,
        )

    with connection.cursor() as cursor:
        # Recheck entitlement at the write boundary in case access changed
        # between displaying and submitting the form.
        if not _has_goal_access(cursor, user_id):
            abort(403)
        for goal_type, value in form.items():
            existing = current_goals.get(goal_type)
            if value["enabled"] and existing:
                cursor.execute(
                    """
                    UPDATE user_goals SET target_minutes = %s
                    WHERE goal_id = %s AND user_id = %s AND is_active
                    """,
                    (value["target_minutes"], existing["goal_id"], user_id),
                )
            elif value["enabled"]:
                cursor.execute(
                    """
                    INSERT INTO user_goals
                        (user_id, goal_type, target_minutes, is_active)
                    VALUES (%s, %s, %s, TRUE)
                    """,
                    (user_id, goal_type, value["target_minutes"]),
                )
            elif existing:
                cursor.execute(
                    """
                    UPDATE user_goals SET is_active = FALSE
                    WHERE goal_id = %s AND user_id = %s AND is_active
                    """,
                    (existing["goal_id"], user_id),
                )
        connection.commit()

    flash("Your tracking goals have been saved.", "success")
    return redirect(url_for("tracking_goals.settings"))
