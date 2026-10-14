"""Time-entry routes for SCRUM-48, SCRUM-51, SCRUM-53, and SCRUM-55."""

import calendar as calendar_module
import psycopg2

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, abort, flash, has_request_context, jsonify, redirect, render_template, request, session, url_for
from psycopg2.errors import ExclusionViolation

from ..db import get_db
from ..achievements import award_achievements, queue_achievement_notifications
from ..metric_values import (
    ENTRY_METRIC_VALUES_SQL,
    insert_metric_values,
    metric_form_state,
    metric_values_from_row,
    prepare_metric_inputs,
    sync_metric_values,
)
from ..label_values import (
    ENTRY_LABEL_VALUES_SQL,
    insert_label_assignments,
    label_form_state,
    label_submission_present,
    prepare_label_inputs,
    label_values_from_row,
    sync_label_assignments,
)
from ..time_entry_validation import has_overlapping_time_entry
from .projects import login_required


bp = Blueprint("time_entries", __name__)
LOCAL_TIME_ZONE = ZoneInfo("Pacific/Auckland")
PROJECT_COLOURS = ("#1769aa", "#167d7f", "#c56a18", "#7c3aed", "#be123c", "#047857", "#9a3412", "#4338ca")


def user_time_zone():
    """Return the signed-in user's validated display timezone."""
    try:
        name = session.get("timezone", "Pacific/Auckland") if has_request_context() else "Pacific/Auckland"
        return ZoneInfo(name)
    except (KeyError, TypeError, ValueError):
        return LOCAL_TIME_ZONE


def current_user_id():
    """Return the signed-in user's id, or ``None`` when no session exists."""
    return session.get("user_id")


def safe_internal_url(value, fallback):
    """Accept a local return path without allowing an external redirect."""
    return value if value and value.startswith("/") and not value.startswith("//") else fallback


def metric_submission_present(form):
    """Return whether a request attempted to change Time Entry Metrics."""
    return bool(form.getlist("metric_ids")) or any(
        key.startswith("metric_value_") for key in form.keys()
    )


def current_metric_form_state(connection, user_id, entry_id=None):
    """Load Metric controls only for a session that may have paid access.

    The database helper still makes the authoritative tier decision. The
    session check avoids an unnecessary query for Free users and preserves
    the existing Time Entry path for them.
    """
    if session.get("subscription_status", "free") not in {"trial", "premium"}:
        return False, []
    return metric_form_state(connection, user_id, entry_id)


def current_label_form_state(connection, user_id, entry_id=None):
    """Avoid loading selectable labels for a known Free new-entry session.

    Existing labels on an entry are still loaded so they remain visible after
    expiry.  Whenever the session says the account may be paid, the database
    helper remains the authority for the current subscription decision.
    """
    if entry_id is None and session.get("subscription_status", "free") not in {
        "trial",
        "premium",
    }:
        return False, []
    return label_form_state(connection, user_id, entry_id)


def accessible_project(project_id, user_id):
    """Return the project and role when the user may record time for it."""
    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT projects.project_id,
                   COALESCE(accessible_project_path(projects.project_id, project_members.user_id), projects.name),
                   project_members.role
            FROM projects
            JOIN project_members ON project_members.project_id = projects.project_id
            WHERE projects.project_id = %s
              AND project_members.user_id = %s
              AND project_members.role IN ('owner', 'collaborator')
              AND projects.archived_at IS NULL
            """,
            (project_id, user_id),
        )
        return cursor.fetchone()


def form_values(form):
    """Return safely redisplayable values from the time-entry form."""
    entry_date = form.get("entry_date", "")
    end_date = form.get("end_date", "")
    start_time = form.get("start_time", "")
    end_time = form.get("end_time", "")

    # Keep accepting the earlier datetime-local field names for existing
    # callers/tests while the UI uses the easier date + start/end time fields.
    start_timestamp = form.get("start_timestamp", "")
    end_timestamp = form.get("end_timestamp", "")
    if not entry_date and start_timestamp:
        try:
            start_value = datetime.fromisoformat(start_timestamp)
            entry_date = start_value.date().isoformat()
            start_time = start_value.strftime("%H:%M")
        except ValueError:
            pass
    if not end_time and end_timestamp:
        try:
            end_value = datetime.fromisoformat(end_timestamp)
            end_date = end_value.date().isoformat()
            end_time = end_value.strftime("%H:%M")
        except ValueError:
            pass

    if entry_date and start_time:
        start_timestamp = f"{entry_date}T{start_time}"
    if end_date and end_time:
        end_timestamp = f"{end_date}T{end_time}"

    return {
        "project_id": form.get("project_id", "").strip(),
        "entry_date": entry_date,
        "end_date": end_date or entry_date,
        "start_time": start_time,
        "end_time": end_time,
        "start_timestamp": start_timestamp,
        "end_timestamp": end_timestamp,
        "activity": form.get("activity", "").strip(),
        "description": form.get("description", "").strip(),
    }


def parse_timestamp(value, label, errors):
    """Parse browser datetime-local input in the user's display timezone."""
    if not value:
        errors.append(f"Enter a {label.lower()}.")
        return None
    try:
        return datetime.fromisoformat(value).replace(tzinfo=user_time_zone())
    except ValueError:
        errors.append(f"Enter a valid {label.lower()}.")
        return None


def validate_time_entry(values):
    """Validate required fields and return parsed timestamps plus errors."""
    errors = []
    start_timestamp = parse_timestamp(values["start_timestamp"], "Start date and time", errors)
    end_timestamp = parse_timestamp(values["end_timestamp"], "End date and time", errors)

    if not values["activity"]:
        errors.append("Enter an activity.")
    elif len(values["activity"]) > 150:
        errors.append("Activity must be 150 characters or fewer.")

    if start_timestamp and end_timestamp and end_timestamp <= start_timestamp:
        errors.append("End time must be later than the start time.")

    return start_timestamp, end_timestamp, errors


def display_timestamp(value):
    """Format a stored timestamp in the team's agreed local display time."""
    if getattr(value, "tzinfo", None) is not None:
        value = value.astimezone(user_time_zone())
    return value.strftime("%d %b %Y, %H:%M")


def local_timestamp(value):
    """Return a database timestamp in the user's timezone."""
    if value.tzinfo is None:
        return value.replace(tzinfo=user_time_zone())
    return value.astimezone(user_time_zone())


def entry_is_active(start_timestamp, end_timestamp, now=None):
    """Return whether an entry is currently in progress and can be finished."""
    current_time = now or datetime.now(user_time_zone())
    return (
        local_timestamp(start_timestamp)
        < current_time
        < local_timestamp(end_timestamp)
    )


def most_recent_eligible_entry(connection, user_id, current_time):
    """Return the user's latest editable entry that started before now."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT te.time_entry_id, te.project_id,
                   COALESCE(accessible_project_path(p.project_id, te.user_id), p.name),
                   te.start_timestamp, te.end_timestamp,
                   te.activity, te.description
            FROM time_entries AS te
            INNER JOIN projects AS p ON p.project_id = te.project_id
            INNER JOIN project_members AS pm
                ON pm.project_id = te.project_id
               AND pm.user_id = te.user_id
               AND pm.role IN ('owner', 'collaborator')
            WHERE te.user_id = %s
              AND te.start_timestamp < %s
            ORDER BY te.start_timestamp DESC, te.time_entry_id DESC
            LIMIT 1
            """,
            (user_id, current_time),
        )
        return cursor.fetchone()


def editable_entry(connection, entry_id, user_id):
    """Load an entry only when its author still has write access to the project."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT te.time_entry_id, te.project_id,
                   COALESCE(accessible_project_path(p.project_id, te.user_id), p.name),
                   te.start_timestamp, te.end_timestamp,
                   te.activity, te.description
            FROM time_entries AS te
            INNER JOIN projects AS p ON p.project_id = te.project_id
            INNER JOIN project_members AS pm
                ON pm.project_id = te.project_id
               AND pm.user_id = te.user_id
               AND pm.role IN ('owner', 'collaborator')
            WHERE te.time_entry_id = %s AND te.user_id = %s
            """,
            (entry_id, user_id),
        )
        return cursor.fetchone()


def entry_form(row):
    """Convert a stored entry to values accepted by the shared form controls."""
    start = row[3].astimezone(user_time_zone()) if row[3].tzinfo else row[3]
    end = row[4].astimezone(user_time_zone()) if row[4].tzinfo else row[4]
    return {
        "entry_date": start.date().isoformat(),
        "end_date": end.date().isoformat(),
        "start_time": start.strftime("%H:%M"),
        "end_time": end.strftime("%H:%M"),
        "activity": row[5],
        "description": row[6] or "",
    }


def valid_filter_date(value):
    """Return an ISO date supplied by the timeline filter, or an empty value."""
    if not value:
        return ""
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return ""


def calendar_week(value):
    """Return the Monday beginning the requested calendar week."""
    try:
        selected_date = date.fromisoformat(value) if value else datetime.now(user_time_zone()).date()
    except ValueError:
        selected_date = datetime.now(user_time_zone()).date()
    return selected_date - timedelta(days=selected_date.weekday())


def calendar_picker_month(value, fallback):
    """Return the first day of the requested picker month."""
    try:
        return datetime.strptime(value, "%Y-%m").date().replace(day=1)
    except (TypeError, ValueError):
        return fallback.replace(day=1)


def shifted_month(month_start, offset):
    """Move a first-of-month date by the requested number of months."""
    month_index = month_start.year * 12 + month_start.month - 1 + offset
    return date(month_index // 12, month_index % 12 + 1, 1)


def calendar_hour_label(hour):
    """Return a compact 12-hour clock label for the fixed 24-hour grid."""
    clock_hour = hour % 24
    suffix = " AM" if clock_hour < 12 else " PM"
    display_hour = clock_hour % 12 or 12
    return f"{display_hour}{suffix}"


@bp.get("/timeline")
@login_required
def overall_timeline():
    """Show the signed-in user's entries across current editable projects."""
    user_id = current_user_id()
    connection = get_db()
    filters = {
        "from_date": valid_filter_date(request.args.get("from_date", "")),
        "to_date": valid_filter_date(request.args.get("to_date", "")),
        "project_id": request.args.get("project_id", type=int),
        "query": request.args.get("query", "").strip()[:150],
        "label_ids": [],
    }

    with connection.cursor() as cursor:
        # Populate the project filter from exactly the same current permissions
        # used by the timeline; viewer-only projects must never be offered.
        cursor.execute(
            """
            SELECT p.project_id,
                   COALESCE(accessible_project_path(p.project_id, pm.user_id), p.name),
                   COALESCE(
                       (
                           SELECT jsonb_agg(
                               jsonb_build_object('label_id', l.label_id, 'name', l.name)
                               ORDER BY LOWER(l.name), l.label_id
                           )
                           FROM labels AS l
                           WHERE l.user_id = %s
                       ),
                       '[]'::jsonb
                   ) AS labels
            FROM projects AS p
            INNER JOIN project_members AS pm ON pm.project_id = p.project_id
            WHERE pm.user_id = %s
              AND pm.role IN ('owner', 'collaborator')
            ORDER BY p.name ASC
            """,
            (user_id, user_id),
        )
        projects = cursor.fetchall()
        allowed_project_ids = {project[0] for project in projects}
        available_labels = (
            projects[0][2]
            if projects and len(projects[0]) > 2 and isinstance(projects[0][2], list)
            else []
        )
        allowed_label_ids = {
            item.get("label_id") for item in available_labels if isinstance(item, dict)
        }
        for value in request.args.getlist("label_ids"):
            try:
                label_id = int(value)
            except (TypeError, ValueError):
                continue
            if label_id in allowed_label_ids and label_id not in filters["label_ids"]:
                filters["label_ids"].append(label_id)
        if filters["project_id"] not in allowed_project_ids:
            filters["project_id"] = None

        conditions = ["te.user_id = %s"]
        parameters = [user_id, user_id]
        if filters["from_date"]:
            conditions.append("te.start_timestamp::date >= %s")
            parameters.append(filters["from_date"])
        if filters["to_date"]:
            conditions.append("te.start_timestamp::date <= %s")
            parameters.append(filters["to_date"])
        if filters["project_id"]:
            conditions.append("te.project_id = %s")
            parameters.append(filters["project_id"])
        if filters["query"]:
            conditions.append(
                "(te.activity ILIKE %s OR COALESCE(te.description, '') ILIKE %s OR p.name ILIKE %s)"
            )
            term = f"%{filters['query']}%"
            parameters.extend((term, term, term))
        if filters["label_ids"]:
            conditions.append(
                "EXISTS (SELECT 1 FROM time_entry_labels AS tel "
                "WHERE tel.time_entry_id = te.time_entry_id "
                "AND tel.label_id = ANY(%s))"
            )
            parameters.append(filters["label_ids"])

        cursor.execute(
            f"""
            SELECT
                te.time_entry_id,
                p.project_id,
                COALESCE(accessible_project_path(p.project_id, te.user_id), p.name),
                te.start_timestamp,
                te.end_timestamp,
                te.activity,
                te.description,
                {ENTRY_METRIC_VALUES_SQL} AS metric_values,
                {ENTRY_LABEL_VALUES_SQL} AS label_values
            FROM time_entries AS te
            INNER JOIN project_members AS pm
                ON pm.project_id = te.project_id
               AND pm.user_id = %s
               AND pm.role IN ('owner', 'collaborator')
            INNER JOIN projects AS p ON p.project_id = te.project_id
            WHERE {' AND '.join(conditions)}
            ORDER BY te.start_timestamp DESC, te.time_entry_id DESC
            """,
            tuple(parameters),
        )
        rows = cursor.fetchall()

    entries = []
    quick_update_available = True
    current_time = datetime.now(user_time_zone())
    for row in rows:
        duration_hours = (row[4] - row[3]).total_seconds() / 3600
        entries.append(
            {
                "time_entry_id": row[0],
                "project_id": row[1],
                "project_name": row[2],
                "start_timestamp": display_timestamp(row[3]),
                "end_timestamp": display_timestamp(row[4]),
                "activity": row[5],
                "description": row[6],
                "metric_values": metric_values_from_row(row),
                "label_values": label_values_from_row(row),
                "duration_hours": f"{duration_hours:.2f}",
                "can_quick_update": not any(filters.values())
                and quick_update_available
                and local_timestamp(row[3]) < current_time,
            }
        )
        if entries[-1]["can_quick_update"]:
            quick_update_available = False

    return render_template(
        "time_entries/timeline.html",
        entries=entries,
        projects=projects,
        available_labels=available_labels,
        filters=filters,
        quick_update_now=current_time.strftime('%Y-%m-%dT%H:%M:%S'),
        quick_update_timezone=str(user_time_zone()),
    )


@bp.get("/project-summary")
@login_required
def project_time_summary():
    """Show the current user's total tracked time for each eligible project."""
    user_id = current_user_id()
    connection = get_db()

    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT
                p.project_id,
                COALESCE(accessible_project_path(p.project_id, %s), p.name),
                COALESCE(
                    SUM(
                        EXTRACT(
                            EPOCH FROM (
                                te.end_timestamp - te.start_timestamp
                            )
                        )
                    ),
                    0
                ) AS total_seconds
            FROM projects AS p
            INNER JOIN project_members AS pm
                ON pm.project_id = p.project_id
            LEFT JOIN time_entries AS te
                ON te.project_id = p.project_id
               AND te.user_id = %s
            WHERE pm.user_id = %s
              AND pm.role IN ('owner', 'collaborator')
            GROUP BY p.project_id, p.name
            ORDER BY LOWER(p.name), p.project_id
            """,
            (user_id, user_id, user_id),
        )
        rows = cursor.fetchall()

    projects = []
    for row in rows:
        total_seconds = float(row[2] or 0)
        projects.append(
            {
                "project_id": row[0],
                "project_name": row[1],
                "total_hours": f"{total_seconds / 3600:.2f}",
            }
        )

    return render_template(
        "time_entries/project_summary.html",
        projects=projects,
    )



@bp.get("/calendar")
@login_required
def calendar_view():
    """Show an actionable, filterable day or week calendar."""
    user_id = current_user_id()
    timezone = user_time_zone()
    today = datetime.now(timezone).date()
    view = "day" if request.args.get("view") == "day" else "week"
    requested_date = calendar_week(request.args.get("date", "")) if view == "day" else None
    if view == "day" and request.args.get("date"):
        try:
            requested_date = date.fromisoformat(request.args["date"])
        except ValueError:
            requested_date = today
    elif view == "day":
        requested_date = today
    week_start = calendar_week(request.args.get("week", requested_date.isoformat() if requested_date else ""))
    range_start = requested_date if view == "day" else week_start
    range_end = range_start + timedelta(days=1 if view == "day" else 7)
    start_boundary = datetime.combine(range_start, time.min, tzinfo=timezone)
    end_boundary = datetime.combine(range_end, time.min, tzinfo=timezone)
    days = [range_start + timedelta(days=offset) for offset in range((range_end - range_start).days)]
    day_entries = {day: [] for day in days}
    connection = get_db()

    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT p.project_id,
                   COALESCE(accessible_project_path(p.project_id, pm.user_id), p.name)
            FROM projects AS p
            INNER JOIN project_members AS pm ON pm.project_id = p.project_id
            WHERE pm.user_id = %s AND pm.role IN ('owner', 'collaborator')
            ORDER BY LOWER(p.name), p.project_id
            """,
            (user_id,),
        )
        project_rows = cursor.fetchall()

    project_ids = {row[0] for row in project_rows}
    raw_selected = request.args.getlist("projects")
    if len(raw_selected) == 1 and "," in raw_selected[0]:
        raw_selected = raw_selected[0].split(",")
    selected_projects = set()
    for value in raw_selected:
        try:
            project_id = int(value)
        except (TypeError, ValueError):
            continue
        if project_id in project_ids:
            selected_projects.add(project_id)

    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            SELECT
                te.time_entry_id,
                p.project_id,
                COALESCE(accessible_project_path(p.project_id, te.user_id), p.name),
                te.start_timestamp,
                te.end_timestamp,
                te.activity,
                te.description,
                {ENTRY_METRIC_VALUES_SQL} AS metric_values
            FROM time_entries AS te
            INNER JOIN project_members AS pm
                ON pm.project_id = te.project_id
               AND pm.user_id = %s
               AND pm.role IN ('owner', 'collaborator')
            INNER JOIN projects AS p ON p.project_id = te.project_id
            WHERE te.user_id = %s
              AND te.end_timestamp > %s
              AND te.start_timestamp < %s
            ORDER BY te.start_timestamp ASC, te.time_entry_id ASC
            """,
            (user_id, user_id, start_boundary, end_boundary),
        )
        rows = cursor.fetchall()

    for row in rows:
        if selected_projects and row[1] not in selected_projects:
            continue
        start_value = row[3].astimezone(timezone) if row[3].tzinfo else row[3].replace(tzinfo=timezone)
        end_value = row[4].astimezone(timezone) if row[4].tzinfo else row[4].replace(tzinfo=timezone)
        visible_start = max(start_value, start_boundary)
        visible_end = min(end_value, end_boundary)
        segment_start = visible_start
        original_duration_minutes = max(1, int((end_value - start_value).total_seconds() / 60))

        # A database entry remains one record, but an overnight entry is drawn
        # as one visual segment per calendar day so it wraps at midnight.
        while segment_start < visible_end:
            entry_day = segment_start.date()
            next_midnight = datetime.combine(
                entry_day + timedelta(days=1),
                time.min,
                tzinfo=timezone,
            )
            segment_end = min(visible_end, next_midnight)
            start_minutes = segment_start.hour * 60 + segment_start.minute
            duration_minutes = max(
                1,
                int((segment_end - segment_start).total_seconds() / 60),
            )
            day_entries[entry_day].append(
                {
                    "time_entry_id": row[0],
                    "project_id": row[1],
                    "project_name": row[2],
                    "start_time": segment_start.strftime("%H:%M"),
                    "end_time": segment_end.strftime("%H:%M"),
                    "full_start_time": start_value.strftime("%d %b %H:%M"),
                    "full_end_time": end_value.strftime("%d %b %H:%M"),
                    "start_iso": start_value.strftime("%Y-%m-%dT%H:%M"),
                    "end_iso": end_value.strftime("%Y-%m-%dT%H:%M"),
                    "original_duration_minutes": original_duration_minutes,
                    "is_active": entry_is_active(start_value, end_value),
                    "activity": row[5],
                    "description": row[6],
                    "metric_values": metric_values_from_row(row),
                    "start_minutes": start_minutes,
                    "duration_minutes": duration_minutes,
                    "is_continuation": segment_start > start_value,
                    "continues_next_day": segment_end < end_value,
                }
            )
            segment_start = segment_end

    # Assign simultaneous entries to stable side-by-side lanes. The database
    # prevents overlaps today, but this also supports imported/shared records.
    for entries in day_entries.values():
        entries.sort(key=lambda item: (item["start_minutes"], item["duration_minutes"]))
        group = []
        group_end = -1
        groups = []
        for entry in entries:
            if group and entry["start_minutes"] >= group_end:
                groups.append(group)
                group = []
                group_end = -1
            group.append(entry)
            group_end = max(group_end, entry["start_minutes"] + entry["duration_minutes"])
        if group:
            groups.append(group)
        for overlap_group in groups:
            lane_ends = []
            for entry in overlap_group:
                lane = next((i for i, end in enumerate(lane_ends) if end <= entry["start_minutes"]), len(lane_ends))
                if lane == len(lane_ends):
                    lane_ends.append(0)
                lane_ends[lane] = entry["start_minutes"] + entry["duration_minutes"]
                entry["lane"] = lane
            lane_count = max(1, len(lane_ends))
            for entry in overlap_group:
                entry["width"] = round(100 / lane_count, 3)
                entry["left"] = round(entry["lane"] * 100 / lane_count, 3)

    all_entries = [entry for entries in day_entries.values() for entry in entries]
    full_day = request.args.get("full_day") == "1"
    grid_start_hour = 0 if full_day else 7
    grid_end_hour = 24 if full_day else 19
    if all_entries and not full_day:
        grid_start_hour = min(grid_start_hour, min(entry["start_minutes"] // 60 for entry in all_entries))
        grid_end_hour = max(grid_end_hour, max(min(24, (entry["start_minutes"] + entry["duration_minutes"] + 59) // 60) for entry in all_entries))
    pixels_per_hour = 44
    grid_height = (grid_end_hour - grid_start_hour) * pixels_per_hour

    for entry in all_entries:
        entry["top"] = round(
            (entry["start_minutes"] - grid_start_hour * 60) / 60 * pixels_per_hour,
            2,
        )
        proportional_height = entry["duration_minutes"] / 60 * pixels_per_hour
        entry["is_compact"] = entry["duration_minutes"] < 60
        entry["height"] = round(
            max(16, proportional_height),
            2,
        )

    calendar_days = [
        {
            "date": day,
            "iso_date": day.isoformat(),
            "weekday": day.strftime("%a"),
            "full_label": day.strftime("%A, %d %B %Y"),
            "day_number": str(day.day),
            "is_today": day == today,
            "entries": day_entries[day],
            "total_hours": f"{sum(entry['duration_minutes'] for entry in day_entries[day]) / 60:.2f}",
        }
        for day in days
    ]
    step = timedelta(days=1 if view == "day" else 7)
    previous_period = range_start - step
    next_period = range_start + step
    picker_month = calendar_picker_month(request.args.get("picker_month"), week_start)
    picker_weeks = calendar_module.Calendar(firstweekday=0).monthdatescalendar(
        picker_month.year,
        picker_month.month,
    )
    picker_months = [
        {
            "number": month_number,
            "short_name": calendar_module.month_abbr[month_number],
            "value": f"{picker_month.year}-{month_number:02d}",
            "is_selected": month_number == picker_month.month,
        }
        for month_number in range(1, 13)
    ]

    shared_args = {
        "view": view,
        "projects": ",".join(str(value) for value in sorted(selected_projects)) or None,
        "full_day": "1" if full_day else None,
    }
    period_key = "date" if view == "day" else "week"
    def calendar_url(period=None, **extra):
        values = dict(shared_args)
        if period is not None:
            values[period_key] = period.isoformat()
        values.update(extra)
        return url_for("time_entries.calendar_view", **{key: value for key, value in values.items() if value is not None})

    projects = [
        {"project_id": row[0], "name": row[1], "colour": PROJECT_COLOURS[index % len(PROJECT_COLOURS)], "selected": row[0] in selected_projects}
        for index, row in enumerate(project_rows)
    ]
    colour_by_project = {project["project_id"]: project["colour"] for project in projects}
    for entry in all_entries:
        entry["colour"] = colour_by_project.get(entry["project_id"], PROJECT_COLOURS[0])

    return render_template(
        "time_entries/calendar.html",
        calendar_days=calendar_days,
        week_start=week_start,
        week_end=week_start + timedelta(days=6),
        range_start=range_start,
        range_end=range_end - timedelta(days=1),
        view=view,
        projects=projects,
        selected_projects=selected_projects,
        previous_url=calendar_url(previous_period),
        next_url=calendar_url(next_period),
        today_url=calendar_url(today if view == "day" else calendar_week(today.isoformat())),
        week_url=url_for("time_entries.calendar_view", week=week_start.isoformat(), projects=shared_args["projects"], full_day=shared_args["full_day"]),
        day_url=url_for("time_entries.calendar_view", view="day", date=(requested_date or today).isoformat(), projects=shared_args["projects"], full_day=shared_args["full_day"]),
        is_current_period=today in days,
        full_day=full_day,
        range_toggle_url=calendar_url(range_start, full_day=None if full_day else "1"),
        timezone_name=getattr(timezone, "key", str(timezone)),
        picker_open=request.args.get("picker") == "open",
        picker_month=picker_month,
        picker_weeks=picker_weeks,
        picker_months=picker_months,
        picker_previous_month=shifted_month(picker_month, -1).strftime("%Y-%m"),
        picker_next_month=shifted_month(picker_month, 1).strftime("%Y-%m"),
        time_slots=[
            {
                "hour": hour,
                "label": calendar_hour_label(hour),
                "top": (hour - grid_start_hour) * pixels_per_hour,
            }
            for hour in range(grid_start_hour, grid_end_hour + 1)
        ],
        grid_height=grid_height,
        grid_start_hour=grid_start_hour,
        grid_end_hour=grid_end_hour,
        pixels_per_hour=pixels_per_hour,
        create_entry_url=url_for("time_entries.create_from_timeline", next=request.full_path),
        current_time_top=((datetime.now(timezone).hour * 60 + datetime.now(timezone).minute - grid_start_hour * 60) / 60 * pixels_per_hour),
    )


@bp.route("/timeline/time-entries/new", methods=("GET", "POST"))
@login_required
def create_from_timeline():
    """Create a time entry from the overall timeline."""
    user_id = current_user_id()
    connection = get_db()
    return_url = safe_internal_url(request.values.get("next"), url_for("time_entries.overall_timeline"))

    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT p.project_id,
                   COALESCE(accessible_project_path(p.project_id, pm.user_id), p.name)
            FROM projects AS p
            INNER JOIN project_members AS pm ON pm.project_id = p.project_id
            WHERE pm.user_id = %s
              AND pm.role IN ('owner', 'collaborator')
            ORDER BY LOWER(p.name), p.project_id
            """,
            (user_id,),
        )
        projects = cursor.fetchall()

    metric_access, available_metrics = current_metric_form_state(connection, user_id)
    metric_inputs, metric_values, metric_errors = prepare_metric_inputs(
        available_metrics
    )
    label_access, available_labels = current_label_form_state(connection, user_id)
    label_inputs, label_ids, label_errors = prepare_label_inputs(available_labels)

    today = datetime.now(user_time_zone()).date().isoformat()
    form = {
        "project_id": request.args.get("project_id", ""),
        "entry_date": request.args.get("entry_date", today),
        "end_date": request.args.get("end_date", request.args.get("entry_date", today)),
        "start_time": request.args.get("start_time", ""),
        "end_time": request.args.get("end_time", ""),
        "activity": request.args.get("activity", ""),
        "description": request.args.get("description", ""),
    }
    errors = []

    if request.method == "POST":
        form = form_values(request.form)
        selected_project = None

        if not metric_access and metric_submission_present(request.form):
            metric_errors = [
                "An active Trial or Premium subscription is required to add Metric values."
            ]
        else:
            metric_inputs, metric_values, metric_errors = prepare_metric_inputs(
                available_metrics, request.form
            )
        errors.extend(metric_errors)
        if not label_access and label_submission_present(request.form):
            label_errors = [
                "An active Trial or Premium subscription is required to apply labels."
            ]
        elif label_access:
            label_inputs, label_ids, label_errors = prepare_label_inputs(
                available_labels, request.form
            )
        errors.extend(label_errors)

        if not form["project_id"]:
            errors.append("Select a project.")
        else:
            try:
                selected_project_id = int(form["project_id"])
            except ValueError:
                errors.append("Select a valid project.")
            else:
                selected_project = accessible_project(selected_project_id, user_id)
                if selected_project is None:
                    errors.append("Select a project you own or collaborate on.")

        start_timestamp, end_timestamp, validation_errors = validate_time_entry(form)
        errors.extend(validation_errors)

        if not errors and has_overlapping_time_entry(
            connection,
            user_id=user_id,
            start_timestamp=start_timestamp,
            end_timestamp=end_timestamp,
        ):
            errors.append("This entry overlaps another one of your time entries.")

        if not errors:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        INSERT INTO time_entries
                            (project_id, user_id, start_timestamp, end_timestamp,
                             activity, description)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        RETURNING time_entry_id
                        """,
                        (
                            selected_project[0],
                            user_id,
                            start_timestamp,
                            end_timestamp,
                            form["activity"],
                            form["description"] or None,
                        ),
                    )
                    new_entry_id = cursor.fetchone()[0]
                    insert_metric_values(cursor, new_entry_id, metric_values)
                    insert_label_assignments(cursor, new_entry_id, label_ids)
                newly_unlocked = award_achievements(
                    connection,
                    user_id,
                    "completed_time_entries",
                    project_id=selected_project[0],
                )
                connection.commit()
            except ExclusionViolation:
                connection.rollback()
                errors.append("This entry overlaps another one of your time entries.")
            except psycopg2.Error:
                connection.rollback()
                errors.append(
                    "The Time Entry and its Metric values could not be saved. "
                    "Check the values and try again."
                )

            if not errors:
                flash("Time entry recorded successfully.", "success")
                queue_achievement_notifications(newly_unlocked)
                return redirect(return_url)

    return render_template(
        "time_entries/create_from_timeline.html",
        projects=projects,
        form=form,
        errors=errors,
        return_url=return_url,
        metric_access=metric_access,
        metric_inputs=metric_inputs,
        label_access=label_access,
        label_inputs=label_inputs,
    )


@bp.route("/projects/<int:project_id>/time-entries/new", methods=("GET", "POST"))
def create(project_id):
    """Create a time entry for a project the signed-in user can contribute to."""
    user_id = current_user_id()
    if user_id is None:
        flash("Log in before recording time.", "warning")
        return redirect(url_for("auth.login"))

    project = accessible_project(project_id, user_id)
    if project is None:
        abort(403)

    connection = get_db()
    metric_access, available_metrics = current_metric_form_state(connection, user_id)
    metric_inputs, metric_values, metric_errors = prepare_metric_inputs(
        available_metrics
    )
    label_access, available_labels = current_label_form_state(connection, user_id)
    label_inputs, label_ids, label_errors = prepare_label_inputs(available_labels)

    if request.method == "GET":
        return render_template(
            "time_entries/create.html",
            project=project,
            form={
                "entry_date": datetime.now(user_time_zone()).date().isoformat(),
                "end_date": datetime.now(user_time_zone()).date().isoformat(),
            },
            errors=[],
            metric_access=metric_access,
            metric_inputs=metric_inputs,
            label_access=label_access,
            label_inputs=label_inputs,
        )

    form = form_values(request.form)
    start_timestamp, end_timestamp, errors = validate_time_entry(form)
    if not metric_access and metric_submission_present(request.form):
        metric_errors = [
            "An active Trial or Premium subscription is required to add Metric values."
        ]
    else:
        metric_inputs, metric_values, metric_errors = prepare_metric_inputs(
            available_metrics, request.form
        )
    errors.extend(metric_errors)
    if not label_access and label_submission_present(request.form):
        label_errors = [
            "An active Trial or Premium subscription is required to apply labels."
        ]
    elif label_access:
        label_inputs, label_ids, label_errors = prepare_label_inputs(
            available_labels, request.form
        )
    errors.extend(label_errors)
    if errors:
        return render_template(
            "time_entries/create.html", project=project, form=form, errors=errors,
            metric_access=metric_access, metric_inputs=metric_inputs,
            label_access=label_access, label_inputs=label_inputs,
        ), 400

    # SCRUM-50: Check every project entry owned by this user before saving.
    # The database exclusion constraint remains the final protection against
    # two concurrent requests passing this check at the same time.
    if has_overlapping_time_entry(
        connection,
        user_id=user_id,
        start_timestamp=start_timestamp,
        end_timestamp=end_timestamp,
    ):
        return (
            render_template(
                "time_entries/create.html",
                project=project,
                form=form,
                errors=[
                    "This time entry conflicts with an existing entry. "
                    "Choose a different time range."
                ],
                metric_access=metric_access,
                metric_inputs=metric_inputs,
                label_access=label_access,
                label_inputs=label_inputs,
            ),
            409,
        )

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO time_entries
                    (project_id, user_id, start_timestamp, end_timestamp, activity, description)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING time_entry_id
                """,
                (
                    project[0],
                    user_id,
                    start_timestamp,
                    end_timestamp,
                    form["activity"],
                    form["description"] or None,
                ),
            )
            new_entry_id = cursor.fetchone()[0]
            insert_metric_values(cursor, new_entry_id, metric_values)
            insert_label_assignments(cursor, new_entry_id, label_ids)
        newly_unlocked = award_achievements(
            connection,
            user_id,
            "completed_time_entries",
            project_id=project[0],
        )
        connection.commit()
    except ExclusionViolation:
        connection.rollback()
        return (
            render_template(
                "time_entries/create.html",
                project=project,
                form=form,
                errors=["This entry overlaps another time entry. Choose a different time range."],
                metric_access=metric_access,
                metric_inputs=metric_inputs,
                label_access=label_access,
                label_inputs=label_inputs,
            ),
            409,
        )
    except psycopg2.Error:
        connection.rollback()
        return (
            render_template(
                "time_entries/create.html", project=project, form=form,
                errors=[
                    "The Time Entry and its Metric values could not be saved. "
                    "Check the values and try again."
                ],
                metric_access=metric_access,
                metric_inputs=metric_inputs,
                label_access=label_access,
                label_inputs=label_inputs,
            ),
            400,
        )

    flash("Time entry recorded successfully.", "success")
    queue_achievement_notifications(newly_unlocked)
    return redirect(url_for("projects.view_project", project_id=project[0]))


@bp.post("/time-entries/<int:entry_id>/finish")
@login_required
def finish(entry_id):
    """Quick-update the user's most recent eligible entry with a chosen end."""
    user_id = current_user_id()
    activity = request.form.get("activity", "").strip()
    description = request.form.get("description", "").strip()
    if not activity or len(activity) > 150:
        flash("Activity is required and must be 150 characters or fewer.", "danger")
        return redirect(url_for("time_entries.overall_timeline"))

    finished_at = datetime.now(user_time_zone())
    connection = get_db()

    selected_entry = most_recent_eligible_entry(connection, user_id, finished_at)
    if selected_entry is None:
        flash("You have no eligible time entry to update.", "info")
        return redirect(url_for("time_entries.overall_timeline"))
    if selected_entry[0] != entry_id:
        flash("Only your most recent eligible time entry can be quick updated.", "danger")
        return redirect(url_for("time_entries.overall_timeline"))

    if "end_timestamp" in request.form:
        errors = []
        finished_at = parse_timestamp(request.form["end_timestamp"], "End date and time", errors)
        if errors or finished_at <= local_timestamp(selected_entry[3]):
            flash(errors[0] if errors else "End time must be later than the start time.", "danger")
            return redirect(safe_internal_url(request.form.get("next"), url_for("time_entries.overall_timeline")))

    if has_overlapping_time_entry(
        connection,
        user_id=user_id,
        start_timestamp=selected_entry[3],
        end_timestamp=finished_at,
        exclude_entry_id=entry_id,
    ):
        flash("The updated time would overlap another time entry.", "danger")
        return redirect(url_for("time_entries.overall_timeline"))

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE time_entries
                SET end_timestamp = %s,
                    activity = %s,
                    description = %s
                WHERE time_entry_id = %s AND user_id = %s
                """,
                (finished_at, activity, description or None, entry_id, user_id),
            )
        newly_unlocked = award_achievements(
            connection,
            user_id,
            "completed_time_entries",
            project_id=selected_entry[1],
        )
        connection.commit()
    except ExclusionViolation:
        connection.rollback()
        flash("The updated time would overlap another time entry.", "danger")
        return redirect(url_for("time_entries.overall_timeline"))

    flash("Time entry updated.", "success")
    queue_achievement_notifications(newly_unlocked)
    return redirect(safe_internal_url(request.form.get("next"), url_for("time_entries.overall_timeline")))


@bp.post("/time-entries/<int:entry_id>/reschedule")
@login_required
def reschedule(entry_id):
    """Move or resize an entry from the calendar after full server validation."""
    user_id = current_user_id()
    connection = get_db()
    entry = editable_entry(connection, entry_id, user_id)
    if entry is None:
        return jsonify(error="Time entry not found."), 404

    errors = []
    start_timestamp = parse_timestamp(request.form.get("start_timestamp", ""), "Start date and time", errors)
    end_timestamp = parse_timestamp(request.form.get("end_timestamp", ""), "End date and time", errors)
    if start_timestamp and end_timestamp and end_timestamp <= start_timestamp:
        errors.append("End time must be later than the start time.")
    if errors:
        return jsonify(error=errors[0]), 400
    if has_overlapping_time_entry(
        connection,
        user_id=user_id,
        start_timestamp=start_timestamp,
        end_timestamp=end_timestamp,
        exclude_entry_id=entry_id,
    ):
        return jsonify(error="This change would overlap another time entry."), 409

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE time_entries
                SET start_timestamp = %s, end_timestamp = %s
                WHERE time_entry_id = %s AND user_id = %s
                """,
                (start_timestamp, end_timestamp, entry_id, user_id),
            )
        newly_unlocked = award_achievements(
            connection,
            user_id,
            "completed_time_entries",
            project_id=entry[1],
        )
        connection.commit()
    except ExclusionViolation:
        connection.rollback()
        return jsonify(error="This change would overlap another time entry."), 409
    queue_achievement_notifications(newly_unlocked)
    return jsonify(ok=True, achievements=newly_unlocked)


@bp.post("/time-entries/<int:entry_id>/delete")
@login_required
def delete(entry_id):
    """Delete one entry owned by the signed-in user with current write access."""
    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            DELETE FROM time_entries AS te
            USING project_members AS pm
            WHERE te.time_entry_id = %s
              AND te.user_id = %s
              AND pm.project_id = te.project_id
              AND pm.user_id = te.user_id
              AND pm.role IN ('owner', 'collaborator')
            RETURNING te.project_id
            """,
            (entry_id, current_user_id()),
        )
        deleted_entry = cursor.fetchone()

    if deleted_entry is None:
        connection.rollback()
        abort(404)

    connection.commit()
    flash("Time entry deleted successfully.", "success")
    return redirect(safe_internal_url(
        request.form.get("next"),
        url_for("projects.view_project", project_id=deleted_entry[0]),
    ))


@bp.get("/time-entries/<int:entry_id>/duplicate")
@login_required
def duplicate(entry_id):
    """Open the record-time form prefilled from an existing editable entry."""
    entry = editable_entry(get_db(), entry_id, current_user_id())
    if entry is None:
        abort(404)
    values = entry_form(entry)
    return redirect(
        url_for(
            "time_entries.create_from_timeline",
            project_id=entry[1],
            entry_date=values["entry_date"],
            end_date=values["end_date"],
            start_time=values["start_time"],
            end_time=values["end_time"],
            activity=values["activity"],
            description=values["description"],
            next=safe_internal_url(request.args.get("next"), url_for("time_entries.overall_timeline")),
        )
    )


@bp.route("/time-entries/<int:entry_id>/edit", methods=("GET", "POST"))
@login_required
def edit(entry_id):
    """Allow an entry's author to update it while they retain project access."""
    user_id = current_user_id()
    connection = get_db()
    entry = editable_entry(connection, entry_id, user_id)
    if entry is None:
        abort(404)

    project = (entry[1], entry[2])
    metric_access, available_metrics = current_metric_form_state(
        connection, user_id, entry_id
    )
    metric_inputs, metric_values, metric_errors = prepare_metric_inputs(
        available_metrics
    )
    label_access, available_labels = current_label_form_state(
        connection, user_id, entry_id
    )
    label_inputs, label_ids, label_errors = prepare_label_inputs(available_labels)
    return_url = safe_internal_url(
        request.values.get("next"),
        url_for("projects.view_project", project_id=entry[1]),
    )
    if request.method == "GET":
        return render_template(
            "time_entries/edit.html",
            project=project,
            form=entry_form(entry),
            errors=[],
            return_url=return_url,
            metric_access=metric_access,
            metric_inputs=metric_inputs,
            label_access=label_access,
            label_inputs=label_inputs,
        )

    form = form_values(request.form)
    start_timestamp, end_timestamp, errors = validate_time_entry(form)
    change_metrics = metric_access or metric_submission_present(request.form)
    change_labels = label_access or label_submission_present(request.form)
    if not metric_access and metric_submission_present(request.form):
        metric_errors = [
            "An active Trial or Premium subscription is required to change Metric values."
        ]
    elif metric_access:
        metric_inputs, metric_values, metric_errors = prepare_metric_inputs(
            available_metrics, request.form
        )
    errors.extend(metric_errors)
    if not label_access and label_submission_present(request.form):
        label_errors = [
            "An active Trial or Premium subscription is required to change labels."
        ]
    elif label_access:
        label_inputs, label_ids, label_errors = prepare_label_inputs(
            available_labels, request.form
        )
    errors.extend(label_errors)
    if errors:
        return render_template(
            "time_entries/edit.html",
            project=project,
            form=form,
            errors=errors,
            return_url=return_url,
            metric_access=metric_access,
            metric_inputs=metric_inputs,
            label_access=label_access,
            label_inputs=label_inputs,
        ), 400

    if has_overlapping_time_entry(
        connection,
        user_id=user_id,
        start_timestamp=start_timestamp,
        end_timestamp=end_timestamp,
        exclude_entry_id=entry_id,
    ):
        return render_template(
            "time_entries/edit.html",
            project=project,
            form=form,
            errors=["This time entry conflicts with an existing entry. Choose a different time range."],
            return_url=return_url,
            metric_access=metric_access,
            metric_inputs=metric_inputs,
            label_access=label_access,
            label_inputs=label_inputs,
        ), 409

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE time_entries
                SET start_timestamp = %s, end_timestamp = %s,
                    activity = %s, description = %s
                WHERE time_entry_id = %s AND user_id = %s
                """,
                (start_timestamp, end_timestamp, form["activity"],
                 form["description"] or None, entry_id, user_id),
            )
            if change_metrics:
                sync_metric_values(
                    cursor, entry_id, metric_values, available_metrics
                )
            if change_labels:
                sync_label_assignments(
                    cursor, entry_id, label_ids, available_labels
                )
        newly_unlocked = award_achievements(
            connection,
            user_id,
            "completed_time_entries",
            project_id=entry[1],
        )
        connection.commit()
    except ExclusionViolation:
        connection.rollback()
        return render_template(
            "time_entries/edit.html", project=project, form=form, return_url=return_url,
            errors=["This entry overlaps another time entry. Choose a different time range."],
            metric_access=metric_access, metric_inputs=metric_inputs,
            label_access=label_access, label_inputs=label_inputs,
        ), 409
    except psycopg2.Error:
        connection.rollback()
        return render_template(
            "time_entries/edit.html", project=project, form=form, return_url=return_url,
            errors=[
                "The Time Entry and its Metric values could not be saved. "
                "Check the values and try again."
            ],
            metric_access=metric_access, metric_inputs=metric_inputs,
            label_access=label_access, label_inputs=label_inputs,
        ), 400

    flash("Time entry updated successfully.", "success")
    queue_achievement_notifications(newly_unlocked)
    return redirect(return_url)
