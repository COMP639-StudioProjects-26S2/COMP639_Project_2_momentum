"""Personal CSV exports and customisable printable timesheets."""

import csv
import io
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, Response, render_template, request, session

from ..db import get_db
from ..project_hierarchy import project_hierarchy_columns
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

PRINTABLE_COLUMNS = {
    "date": {"label": "Date"},
    "start": {"label": "Start"},
    "end": {"label": "End"},
    "project_name": {"label": "Project"},
    "activity": {"label": "Activity"},
    "description": {"label": "Description"},
    "duration": {"label": "Duration", "numeric": True},
}
DEFAULT_PRINTABLE_COLUMNS = list(PRINTABLE_COLUMNS)
PRINTABLE_FORMATS = {
    "date_format": {"dmy", "ymd"},
    "time_format": {"24", "12"},
    "duration_format": {"hours_minutes", "decimal", "clock"},
}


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


def display_entry(entry):
    """Convert a database row into values shared by preview and CSV output."""
    entry_start, entry_end, project_name, activity, description = entry
    duration_hours = (entry_end - entry_start).total_seconds() / 3600

    return {
        "start_timestamp": format_csv_timestamp(entry_start),
        "end_timestamp": format_csv_timestamp(entry_end),
        "project_name": project_name,
        "project_hierarchy": project_hierarchy_columns(project_name),
        "activity": activity,
        "description": description or "",
        "duration": f"{duration_hours:.2f}",
    }


def _printable_projects(cursor, user_id):
    """Return every current project membership available to the user."""
    cursor.execute(
        """
        SELECT p.project_id,
               COALESCE(accessible_project_path(p.project_id, pm.user_id), p.name)
        FROM projects AS p
        INNER JOIN project_members AS pm ON pm.project_id = p.project_id
        WHERE pm.user_id = %s
          AND p.archived_at IS NULL
        ORDER BY LOWER(p.name), p.project_id
        """,
        (user_id,),
    )
    return [{"project_id": row[0], "name": row[1]} for row in cursor.fetchall()]


def _has_printable_access(cursor, user_id):
    """Enforce the active Trial/Premium requirement on the server."""
    cursor.execute("SELECT subscription_tier_at(%s)", (user_id,))
    row = cursor.fetchone()
    return bool(row and row[0] in {"trial", "premium"})


def _printable_form(source):
    """Clean and validate project, period and CMP2-40 display options."""
    selected_ids = []
    for value in source.getlist("project_ids"):
        try:
            project_id = int(value)
        except (TypeError, ValueError):
            continue
        if project_id not in selected_ids:
            selected_ids.append(project_id)

    form = {
        "project_ids": selected_ids,
        "start_date": source.get("start_date", "").strip(),
        "end_date": source.get("end_date", "").strip(),
        "columns": [],
        "column_order": [],
        "date_format": source.get("date_format", "dmy"),
        "time_format": source.get("time_format", "24"),
        "duration_format": source.get("duration_format", "hours_minutes"),
    }
    errors = []
    if not selected_ids:
        errors.append("Select at least one project.")

    submitted_columns = source.getlist("columns")
    submitted_order = source.getlist("column_order")
    unknown_columns = set(submitted_columns + submitted_order) - set(PRINTABLE_COLUMNS)
    if unknown_columns:
        errors.append("Choose only available timesheet columns.")
    selected_columns = list(dict.fromkeys(
        column for column in submitted_columns if column in PRINTABLE_COLUMNS
    ))
    ordered_columns = list(dict.fromkeys(
        column for column in submitted_order if column in selected_columns
    ))
    ordered_columns.extend(
        column for column in selected_columns if column not in ordered_columns
    )
    form["columns"] = ordered_columns
    form["column_order"] = list(dict.fromkeys(
        column for column in submitted_order if column in PRINTABLE_COLUMNS
    ))
    form["column_order"].extend(
        column for column in DEFAULT_PRINTABLE_COLUMNS
        if column not in form["column_order"]
    )
    if not selected_columns:
        errors.append("Select at least one column.")

    for field, choices in PRINTABLE_FORMATS.items():
        if form[field] not in choices:
            errors.append("Choose valid date, time, and duration formats.")
            break

    try:
        start_date = date.fromisoformat(form["start_date"])
        end_date = date.fromisoformat(form["end_date"])
    except (TypeError, ValueError):
        errors.append("Enter a valid start and end date.")
        return form, errors, None, None

    if end_date < start_date:
        errors.append("End date cannot be earlier than start date.")
    return form, errors, start_date, end_date


def _printable_entries(cursor, user_id, project_ids, start_date, end_date):
    """Load the user's completed entries for the inclusive reporting period."""
    start_timestamp = datetime.combine(start_date, time.min, LOCAL_TIME_ZONE)
    end_timestamp = datetime.combine(
        end_date + timedelta(days=1), time.min, LOCAL_TIME_ZONE
    )
    cursor.execute(
        """
        SELECT te.project_id,
               COALESCE(accessible_project_path(p.project_id, te.user_id), p.name),
               te.start_timestamp, te.end_timestamp,
               te.activity, te.description
        FROM time_entries AS te
        INNER JOIN projects AS p ON p.project_id = te.project_id
        WHERE te.user_id = %s
          AND te.project_id = ANY(%s)
          AND te.end_timestamp IS NOT NULL
          AND te.start_timestamp >= %s
          AND te.end_timestamp < %s
        ORDER BY te.start_timestamp, te.time_entry_id
        """,
        (user_id, project_ids, start_timestamp, end_timestamp),
    )
    return cursor.fetchall()


def _duration_text(total_seconds, duration_format="hours_minutes"):
    if duration_format == "decimal":
        return f"{total_seconds / 3600:.2f}"
    if duration_format == "clock":
        hours, remainder = divmod(int(round(total_seconds)), 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    total_minutes = int(round(total_seconds / 60))
    hours, minutes = divmod(total_minutes, 60)
    return f"{hours}h {minutes:02d}m"


def _time_text(value, time_format):
    text = value.strftime("%I:%M %p") if time_format == "12" else value.strftime("%H:%M")
    return text.lstrip("0") if time_format == "12" else text


def _date_text(value, date_format):
    return value.strftime("%Y-%m-%d" if date_format == "ymd" else "%d/%m/%Y")


def _printable_report(projects, rows, start_date, end_date, form):
    """Build the one canonical report used by preview, HTML and PDF."""
    entries = []
    total_seconds = 0
    for project_id, project_name, entry_start, entry_end, activity, description in rows:
        seconds = (entry_end - entry_start).total_seconds()
        total_seconds += seconds
        if entry_start.tzinfo is not None:
            entry_start = entry_start.astimezone(LOCAL_TIME_ZONE)
            entry_end = entry_end.astimezone(LOCAL_TIME_ZONE)
        entries.append(
            {
                "project_id": project_id,
                "project_name": project_name,
                "date": _date_text(entry_start, form["date_format"]),
                "start": _time_text(entry_start, form["time_format"]),
                "end": _time_text(entry_end, form["time_format"]),
                "activity": activity,
                "description": description or "",
                "duration": _duration_text(seconds, form["duration_format"]),
            }
        )
    return {
        "projects": projects,
        "period": f"{_date_text(start_date, form['date_format'])} to {_date_text(end_date, form['date_format'])}",
        "entries": entries,
        "total_duration": _duration_text(total_seconds, form["duration_format"]),
        "columns": [
            {"key": key, **PRINTABLE_COLUMNS[key]} for key in form["columns"]
        ],
    }


def _pdf_escape(value):
    return str(value).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf_bytes(report):
    """Create a small, dependency-free PDF containing the canonical report."""
    lines = [
        (16, "Momentum printable timesheet"),
        (10, "Projects: " + ", ".join(project["name"] for project in report["projects"])),
        (10, "Reporting period: " + report["period"]),
        (10, ""),
        (9, " | ".join(column["label"] for column in report["columns"])),
    ]
    for entry in report["entries"]:
        text = " | ".join(
            str(entry[column["key"]] or "-") for column in report["columns"]
        )
        while len(text) > 105:
            lines.append((8, text[:105]))
            text = text[105:]
        lines.append((8, text))
    if not report["entries"]:
        lines.append((9, "No time entries match this reporting period."))
    lines.extend([(10, ""), (11, "Total tracked duration: " + report["total_duration"])])

    page_chunks = [lines[index:index + 48] for index in range(0, len(lines), 48)]
    objects = [None, None, None]
    page_ids = []
    for chunk in page_chunks:
        content_parts = ["BT", "50 790 Td"]
        for size, line in chunk:
            content_parts.extend(
                [f"/F1 {size} Tf", f"({_pdf_escape(line)}) Tj", "0 -15 Td"]
            )
        content_parts.append("ET")
        stream = "\n".join(content_parts).encode("latin-1", "replace")
        content_id = len(objects) + 1
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        page_id = len(objects) + 1
        page_ids.append(page_id)
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>".encode()
        )
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode()
    objects[2] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"

    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n".encode()
    )
    return bytes(output)


@bp.route("/printable", methods=("GET", "POST"))
@login_required
def printable_timesheet():
    """Select, preview and generate a fixed-format printable timesheet."""
    connection = get_db()
    with connection.cursor() as cursor:
        allowed = _has_printable_access(cursor, session["user_id"])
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
        writer.writerow([
            entry["start_timestamp"], entry["end_timestamp"],
            entry["project_name"], entry["activity"],
            entry["description"], entry["duration"],
        ])

    return Response(
        output.getvalue(),
        content_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition":
                "attachment; filename=momentum_timesheet.csv"
        },
    )
