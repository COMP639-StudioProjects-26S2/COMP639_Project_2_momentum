"""Time-entry form validation and calendar display calculations.

Form functions accept mapping-like inputs and return normalised values or
errors. Timezone conversion uses the current user setting with a safe fallback.
"""

from datetime import date, datetime, timedelta

from ..timezones import user_time_zone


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
    start_timestamp = parse_timestamp(
        values["start_timestamp"], "Start date and time", errors
    )
    end_timestamp = parse_timestamp(
        values["end_timestamp"], "End date and time", errors
    )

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
        selected_date = (
            date.fromisoformat(value)
            if value
            else datetime.now(user_time_zone()).date()
        )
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
