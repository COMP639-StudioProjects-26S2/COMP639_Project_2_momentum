"""Personal timesheet CSV export routes for US24."""

import csv
import io
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Blueprint, Response, render_template, request, session

from ..db import get_db
from .projects import login_required


bp = Blueprint("timesheet_export", __name__, url_prefix="/timesheet")

LOCAL_TIME_ZONE = ZoneInfo("Pacific/Auckland")

CSV_HEADERS = [
    "Start Timestamp",
    "End Timestamp",
    "Project Name",
    "Activity",
    "Description",
    "Duration",
]


def parse_local_timestamp(value):
    """Parse a datetime-local value using the application's local timezone."""
    parsed_value = datetime.fromisoformat(value)

    if parsed_value.tzinfo is None:
        return parsed_value.replace(tzinfo=LOCAL_TIME_ZONE)

    return parsed_value.astimezone(LOCAL_TIME_ZONE)


def format_csv_timestamp(value):
    """Format a database timestamp using the required CSV format."""
    if value.tzinfo is not None:
        value = value.astimezone(LOCAL_TIME_ZONE)

    return value.strftime("%Y-%m-%d %H:%M:%S")


def matching_entries(user_id, start_timestamp, end_timestamp):
    """Export recorded work from time_entries, never planning task rows.

    Closed task sessions already create ordinary time entries. Do not join or
    filter by the task's current status: paused tasks and locked/deleted tasks
    can still have recorded work that belongs in this export (CMP2-31).
    """
    connection = get_db()

    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT
                te.start_timestamp,
                te.end_timestamp,
                p.name,
                te.activity,
                te.description
            FROM time_entries AS te
            INNER JOIN projects AS p
                ON p.project_id = te.project_id
            INNER JOIN project_members AS pm
                ON pm.project_id = te.project_id
               AND pm.user_id = %s
               AND pm.role IN ('owner', 'collaborator')
            WHERE te.user_id = %s
              AND te.start_timestamp >= %s
              AND te.end_timestamp <= %s
            ORDER BY te.start_timestamp, te.time_entry_id
            """,
            (user_id, user_id, start_timestamp, end_timestamp),
        )
        return cursor.fetchall()


def display_entry(entry):
    """Convert a database row into values shared by preview and CSV output."""
    entry_start, entry_end, project_name, activity, description = entry
    duration_hours = (entry_end - entry_start).total_seconds() / 3600

    return {
        "start_timestamp": format_csv_timestamp(entry_start),
        "end_timestamp": format_csv_timestamp(entry_end),
        "project_name": project_name,
        "activity": activity,
        "description": description or "",
        "duration": f"{duration_hours:.2f}",
    }


@bp.route("/export", methods=("GET", "POST"))
@login_required
def export_timesheet():
    """Display the export form or generate the user's CSV timesheet."""
    form_values = {
        "start_timestamp": request.form.get("start_timestamp", ""),
        "end_timestamp": request.form.get("end_timestamp", ""),
    }

    if request.method == "GET":
        return render_template(
            "time_entries/export.html",
            form_values=form_values,
            error=None,
            preview_entries=None,
        )

    try:
        start_timestamp = parse_local_timestamp(
            form_values["start_timestamp"]
        )
        end_timestamp = parse_local_timestamp(
            form_values["end_timestamp"]
        )
    except (TypeError, ValueError):
        return (
            render_template(
                "time_entries/export.html",
                form_values=form_values,
                error="Enter a valid start and end timestamp.",
                preview_entries=None,
            ),
            400,
        )

    if end_timestamp < start_timestamp:
        return (
            render_template(
                "time_entries/export.html",
                form_values=form_values,
                error="End timestamp cannot be earlier than start timestamp.",
                preview_entries=None,
            ),
            400,
        )

    entries = matching_entries(
        session["user_id"], start_timestamp, end_timestamp
    )
    displayed_entries = [display_entry(entry) for entry in entries]

    if request.form.get("action") == "preview":
        return render_template(
            "time_entries/export.html",
            form_values=form_values,
            error=None,
            preview_entries=displayed_entries,
        )

    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(CSV_HEADERS)

    for entry in displayed_entries:
        writer.writerow(
            [
                entry["start_timestamp"],
                entry["end_timestamp"],
                entry["project_name"],
                entry["activity"],
                entry["description"],
                entry["duration"],
            ]
        )

    return Response(
        output.getvalue(),
        content_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition":
                "attachment; filename=momentum_timesheet.csv"
        },
    )
