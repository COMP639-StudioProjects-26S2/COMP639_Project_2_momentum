"""Task form validation and overdue-date rules."""

from datetime import date, datetime

from ..timezones import user_time_zone


def _task_form(source):
    """Normalise the task fields before validation or redisplay."""
    return {
        "title": " ".join(source.get("title", "").split()),
        "description": source.get("description", "").strip(),
        "due_date": source.get("due_date", "").strip(),
        "metric_action": source.get("metric_action", "keep").strip(),
        "metric_id": source.get("metric_id", "").strip(),
        "metric_target": source.get("metric_target", "").strip(),
        "history_mode": source.get("history_mode", "latest_10").strip(),
    }


def validate_task_form(source):
    """Return a cleaned task form and plain-language validation errors."""
    form = _task_form(source)
    errors = []

    if not form["title"]:
        errors.append("Enter a task title.")
    elif len(form["title"]) > 150:
        errors.append("Task title must be 150 characters or fewer.")

    if not form["description"]:
        errors.append("Enter a task description.")

    if form["due_date"]:
        try:
            date.fromisoformat(form["due_date"])
        except ValueError:
            errors.append("Enter a valid due date.")

    return form, errors


def _task_edit_form(source, assignable_members):
    """Validate editable task details and a current actionable assignee."""
    form, errors = validate_task_form(source)
    assignee_value = source.get("assigned_to_user_id", "").strip()
    form["assigned_to_user_id"] = assignee_value
    assignee_id = None
    if assignee_value:
        try:
            assignee_id = int(assignee_value)
        except ValueError:
            errors.append("Select a valid assignee.")
        else:
            eligible_ids = {member["user_id"] for member in assignable_members}
            if assignee_id not in eligible_ids:
                errors.append(
                    "Select a current project Owner or Collaborator as assignee."
                )
    return form, assignee_id, errors


def task_is_overdue(task, today=None):
    """Return whether an unfinished task was scheduled before the viewer's today."""
    scheduled_date = task["due_date"]
    if task["status"] == "completed" or scheduled_date is None:
        return False
    if isinstance(scheduled_date, str):
        scheduled_date = date.fromisoformat(scheduled_date)
    return scheduled_date < (today or datetime.now(user_time_zone()).date())
