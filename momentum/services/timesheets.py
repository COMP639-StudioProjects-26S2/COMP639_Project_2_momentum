"""Timesheet validation, display formatting, and dependency-free PDF output."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from ..project_hierarchy import project_hierarchy_columns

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
    selected_columns = list(
        dict.fromkeys(
            column for column in submitted_columns if column in PRINTABLE_COLUMNS
        )
    )
    ordered_columns = list(
        dict.fromkeys(
            column for column in submitted_order if column in selected_columns
        )
    )
    ordered_columns.extend(
        column for column in selected_columns if column not in ordered_columns
    )
    form["columns"] = ordered_columns
    form["column_order"] = list(
        dict.fromkeys(
            column for column in submitted_order if column in PRINTABLE_COLUMNS
        )
    )
    form["column_order"].extend(
        column
        for column in DEFAULT_PRINTABLE_COLUMNS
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
    text = (
        value.strftime("%I:%M %p") if time_format == "12" else value.strftime("%H:%M")
    )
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
        "columns": [{"key": key, **PRINTABLE_COLUMNS[key]} for key in form["columns"]],
    }


def _pdf_escape(value):
    return str(value).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf_bytes(report):
    """Create a small, dependency-free PDF containing the canonical report."""
    lines = [
        (16, "Momentum printable timesheet"),
        (
            10,
            "Projects: " + ", ".join(project["name"] for project in report["projects"]),
        ),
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
    lines.extend(
        [(10, ""), (11, "Total tracked duration: " + report["total_duration"])]
    )

    page_chunks = [lines[index : index + 48] for index in range(0, len(lines), 48)]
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
        objects.append(
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"
        )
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
