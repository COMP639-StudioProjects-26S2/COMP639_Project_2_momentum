"""Allowlisted export fields, value conversion, and daily time aggregation."""

from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

CUSTOM_EXPORT_FIELDS = {
    "project": {"label": "Project", "index": 0},
    "user": {"label": "User", "index": 1},
    "start_time": {"label": "Start Time", "index": 2},
    "end_time": {"label": "End Time", "index": 3},
    "activity": {"label": "Activity", "index": 4},
    "description": {"label": "Description", "index": 5},
    "duration": {"label": "Duration", "index": 6},
    "labels": {"label": "Labels", "index": 7},
}
CUSTOM_SUMMARY_GROUPS = {
    "project": {"label": "Project", "index": 0},
    "activity": {"label": "Activity", "index": 4},
    "user": {"label": "User", "index": 1},
    "labels": {"label": "Labels", "index": 7},
}
CUSTOM_SUMMARISATIONS = ("detailed", "daily")
CUSTOM_EXPORT_FORMATS = ("csv", "json")


def selected_custom_export_fields(submitted_fields):
    """Return valid requested fields in the server-defined display order."""
    submitted = set(submitted_fields)
    return [field for field in CUSTOM_EXPORT_FIELDS if field in submitted]


def custom_export_rows(entries, selected_fields):
    """Project database rows onto the selected, allowlisted output fields."""
    return [
        [row[CUSTOM_EXPORT_FIELDS[field]["index"]] for field in selected_fields]
        for row in entries
    ]


def summarise_custom_export_data(entries, submitted_groups):
    """Aggregate entry duration by calendar day and allowlisted dimensions."""
    groups = [field for field in CUSTOM_SUMMARY_GROUPS if field in submitted_groups]
    totals = {}

    for entry in entries:
        if not entry[2] or not entry[3]:
            continue

        entry_start = datetime.fromisoformat(str(entry[2]))
        entry_end = datetime.fromisoformat(str(entry[3]))
        group_values = tuple(
            entry[CUSTOM_SUMMARY_GROUPS[field]["index"]] for field in groups
        )

        current = entry_start
        while current < entry_end:
            next_midnight = (current + timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            segment_end = min(entry_end, next_midnight)
            segment_hours = Decimal(
                str((segment_end - current).total_seconds())
            ) / Decimal("3600")
            key = (current.date().isoformat(), *group_values)
            totals[key] = totals.get(key, Decimal("0")) + segment_hours
            current = segment_end

    rows = [
        [*key, str(duration.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))]
        for key, duration in sorted(totals.items(), key=lambda item: item[0])
    ]
    return ["date", *groups, "duration"], rows


def custom_output_labels(selected_fields):
    """Return output labels for detailed or summarised field identifiers."""
    labels = {"date": "Date", "duration": "Duration"}
    labels.update({key: field["label"] for key, field in CUSTOM_EXPORT_FIELDS.items()})
    return [labels[field] for field in selected_fields]


def json_export_value(field, value):
    """Convert an output value to the documented JSON representation."""
    if value is None:
        return None
    if field in ("start_time", "end_time"):
        return str(value).replace(" ", "T", 1)
    if field == "date":
        return str(value)[:10]
    if field == "duration":
        return float(value)
    return value


def calculate_daily_totals(entries, period_start, period_end):
    """Return {ISO date: {project name: hours}} clipped to a reporting period.

    Entries start with (start timestamp, end timestamp, project name). Split
    overnight records at midnight; exclude portions outside the selected period.
    """
    daily_totals = {}

    for entry in entries:
        start_timestamp = entry[0]
        end_timestamp = entry[1]
        project_name = entry[2]

        if start_timestamp.tzinfo and not period_start.tzinfo:
            period_start = period_start.replace(tzinfo=start_timestamp.tzinfo)
            period_end = period_end.replace(tzinfo=start_timestamp.tzinfo)

        actual_start = max(start_timestamp, period_start)
        actual_end = min(end_timestamp, period_end)

        current = actual_start
        while current < actual_end:
            next_day = (current + timedelta(days=1)).replace(
                hour=0,
                minute=0,
                second=0,
                microsecond=0,
            )
            segment_end = min(actual_end, next_day)
            duration_hours = (segment_end - current).total_seconds() / 3600.0
            day_key = current.strftime("%Y-%m-%d")

            daily_totals.setdefault(day_key, {})
            daily_totals[day_key][project_name] = (
                daily_totals[day_key].get(project_name, 0.0) + duration_hours
            )

            current = segment_end

    return daily_totals
