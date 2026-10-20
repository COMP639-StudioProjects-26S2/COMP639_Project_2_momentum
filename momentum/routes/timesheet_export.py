"""Personal CSV exports and customisable printable timesheets."""

import csv
import io

from flask import Blueprint, Response, render_template, request, session

from ..auth import login_required
from ..db import get_db
from ..repositories.timesheets import _printable_entries, _printable_projects
from ..services.timesheets import (
    CSV_HEADERS,
    DEFAULT_PRINTABLE_COLUMNS,
    PRINTABLE_COLUMNS,
    _pdf_bytes,
    _printable_form,
    _printable_report,
    display_entry,
    parse_local_timestamp,
)
from ..subscription_state import has_premium_access

bp = Blueprint("timesheet_export", __name__, url_prefix="/timesheet")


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
                COALESCE(accessible_project_path(p.project_id, te.user_id), p.name),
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


@bp.route("/printable", methods=("GET", "POST"))
@login_required
def printable_timesheet():
    """Select, preview and generate a fixed-format printable timesheet."""
    connection = get_db()
    with connection.cursor() as cursor:
        allowed = has_premium_access(cursor, session["user_id"])
        projects = _printable_projects(cursor, session["user_id"]) if allowed else []

    empty_form = {
        "project_ids": [],
        "start_date": "",
        "end_date": "",
        "columns": DEFAULT_PRINTABLE_COLUMNS,
        "column_order": DEFAULT_PRINTABLE_COLUMNS,
        "date_format": "dmy",
        "time_format": "24",
        "duration_format": "hours_minutes",
    }
    if not allowed or request.method == "GET":
        return render_template(
            "time_entries/printable_form.html",
            feature_locked=not allowed,
            projects=projects,
            form=empty_form,
            errors=[],
            report=None,
            printable_columns=PRINTABLE_COLUMNS,
        )

    form, errors, start_date, end_date = _printable_form(request.form)
    allowed_ids = {project["project_id"] for project in projects}
    if any(project_id not in allowed_ids for project_id in form["project_ids"]):
        errors.append("Select only projects you are authorised to access.")
    selected_projects = [
        project for project in projects if project["project_id"] in form["project_ids"]
    ]
    if errors:
        return (
            render_template(
                "time_entries/printable_form.html",
                feature_locked=False,
                projects=projects,
                form=form,
                errors=errors,
                report=None,
                printable_columns=PRINTABLE_COLUMNS,
            ),
            400,
        )

    with connection.cursor() as cursor:
        rows = _printable_entries(
            cursor, session["user_id"], form["project_ids"], start_date, end_date
        )
    report = _printable_report(selected_projects, rows, start_date, end_date, form)
    action = request.form.get("action", "preview")
    if action == "html":
        return render_template("time_entries/printable_output.html", report=report)
    if action == "pdf":
        return Response(
            _pdf_bytes(report),
            content_type="application/pdf",
            headers={
                "Content-Disposition": "attachment; filename=momentum-timesheet.pdf"
            },
        )
    return render_template(
        "time_entries/printable_form.html",
        feature_locked=False,
        projects=projects,
        form=form,
        errors=[],
        report=report,
        printable_columns=PRINTABLE_COLUMNS,
    )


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
        start_timestamp = parse_local_timestamp(form_values["start_timestamp"])
        end_timestamp = parse_local_timestamp(form_values["end_timestamp"])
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

    entries = matching_entries(session["user_id"], start_timestamp, end_timestamp)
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
        headers={"Content-Disposition": "attachment; filename=momentum_timesheet.csv"},
    )
