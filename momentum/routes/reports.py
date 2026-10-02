"""Reporting routes for exports and visual overviews."""

import csv
import io
from datetime import datetime, timedelta

from flask import (
    Blueprint,
    Response,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
import psycopg2

from ..db import (
    get_csv_export_data,
    get_db,
    get_exportable_projects,
    export_error_message,
    validate_export_request,
    verify_user_projects,
)


bp = Blueprint("reports", __name__, url_prefix="/reports")


# Field identifiers, labels and data positions are controlled here rather than
# accepted from the request. This keeps output schemas on a small allowlist.
CUSTOM_EXPORT_FIELDS = {
    "project": {"label": "Project", "index": 0},
    "user": {"label": "User", "index": 1},
    "start_time": {"label": "Start Time", "index": 2},
    "end_time": {"label": "End Time", "index": 3},
    "activity": {"label": "Activity", "index": 4},
    "description": {"label": "Description", "index": 5},
    "duration": {"label": "Duration", "index": 6},
}


def effective_subscription_tier(user_id):
    """Return the database-calculated subscription tier for ``user_id``.

    The database function evaluates the current timestamp, so an expired trial
    or subscription is treated as Free even when its stored row has not yet
    been cleaned up by a background expiry job.
    """
    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute("SELECT subscription_tier_at(%s)", (user_id,))
        row = cursor.fetchone()
    return row[0] if row else "free"


@bp.route("/custom", methods=["GET", "POST"])
def custom_reporting():
    """Select data and fields for a Premium-only custom CSV export."""
    if not session.get("user_id"):
        flash("Please log in to access Custom Reporting.", "danger")
        return redirect(url_for("auth.login", next=request.path))

    # This check is intentionally on the route rather than only in navigation:
    # a Free or expired account must not be able to reach this page by URL.
    tier = effective_subscription_tier(session["user_id"])
    if tier not in ("trial", "premium"):
        return render_template(
            "reports/custom_reporting.html",
            subscription_tier="free",
            feature_locked=True,
        )

    user_id = session["user_id"]
    projects = get_custom_exportable_projects(user_id)
    form_values = {
        "start_date": request.form.get("start_date", ""),
        "end_date": request.form.get("end_date", ""),
        "project_ids": request.form.getlist("project_ids"),
        "fields": request.form.getlist("fields"),
    }

    if request.method == "GET":
        form_values["fields"] = list(CUSTOM_EXPORT_FIELDS)

    if request.method == "POST":
        errors, selected_projects, start_date, end_date = validate_custom_export_form(
            user_id, form_values
        )
        if errors:
            return render_template(
                "reports/custom_reporting.html",
                subscription_tier=tier,
                projects=projects,
                form_values=form_values,
                errors=errors,
                preview_entries=None,
                export_fields=CUSTOM_EXPORT_FIELDS,
            ), 400

        entries = get_custom_export_data(
            user_id, selected_projects, start_date, end_date
        )
        selected_fields = selected_custom_export_fields(form_values["fields"])
        if request.form.get("action") == "preview":
            return render_template(
                "reports/custom_reporting.html",
                subscription_tier=tier,
                projects=projects,
                form_values=form_values,
                errors=[],
                preview_entries=entries,
                export_fields=CUSTOM_EXPORT_FIELDS,
                selected_fields=selected_fields,
            )

        return custom_csv_response(entries, selected_fields, start_date, end_date)

    return render_template(
        "reports/custom_reporting.html",
        subscription_tier=tier,
        projects=projects,
        form_values=form_values,
        errors=[],
        preview_entries=None,
        export_fields=CUSTOM_EXPORT_FIELDS,
    )


def get_custom_exportable_projects(user_id):
    """Return projects the user can export, including accessible archives."""
    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT p.project_id, p.name, p.archived_at IS NOT NULL AS is_archived
            FROM projects AS p
            INNER JOIN project_members AS pm ON pm.project_id = p.project_id
            WHERE pm.user_id = %s AND pm.role IN ('owner', 'collaborator')
            ORDER BY p.archived_at IS NOT NULL, LOWER(p.name), p.project_id
            """,
            (user_id,),
        )
        return cursor.fetchall()


def valid_custom_export_projects(user_id, project_ids):
    """Check submitted IDs again so modified form data cannot reveal records."""
    if not project_ids:
        return False
    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT COUNT(DISTINCT pm.project_id)
            FROM project_members AS pm
            WHERE pm.user_id = %s
              AND pm.role IN ('owner', 'collaborator')
              AND pm.project_id = ANY(%s)
            """,
            (user_id, project_ids),
        )
        return cursor.fetchone()[0] == len(set(project_ids))


def validate_custom_export_form(user_id, form_values):
    """Validate selection and dates before any report rows are queried."""
    errors = []
    try:
        project_ids = [int(value) for value in form_values["project_ids"]]
    except ValueError:
        project_ids = []
        errors.append("Choose valid projects for the custom export.")

    if not project_ids and not errors:
        errors.append("Select at least one project for the custom export.")
    elif project_ids and not valid_custom_export_projects(user_id, project_ids):
        errors.append("You cannot export data from one or more selected projects.")

    start_date = end_date = None
    try:
        start_date = datetime.strptime(form_values["start_date"], "%Y-%m-%d").date()
        end_date = datetime.strptime(form_values["end_date"], "%Y-%m-%d").date()
    except ValueError:
        errors.append("Enter a valid start date and end date.")
    else:
        if end_date < start_date:
            errors.append("End date cannot be earlier than start date.")

    selected_fields = form_values.get("fields", [])
    if not selected_fields:
        errors.append("Select at least one field for the custom export.")
    elif any(field not in CUSTOM_EXPORT_FIELDS for field in selected_fields):
        errors.append("Choose fields from the available custom export fields.")

    return errors, project_ids, start_date, end_date


def get_custom_export_data(user_id, project_ids, start_date, end_date):
    """Fetch only the signed-in user's selected project data, inclusively."""
    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT
                p.name,
                u.username,
                to_char(te.start_timestamp, 'YYYY-MM-DD HH24:MI:SS'),
                to_char(te.end_timestamp, 'YYYY-MM-DD HH24:MI:SS'),
                te.activity,
                te.description,
                ROUND((EXTRACT(EPOCH FROM (te.end_timestamp - te.start_timestamp))
                    / 3600.0)::numeric, 2)::text
            FROM time_entries AS te
            INNER JOIN projects AS p ON p.project_id = te.project_id
            INNER JOIN users AS u ON u.user_id = te.user_id
            WHERE te.user_id = %s
              AND te.project_id = ANY(%s)
              AND te.start_timestamp >= %s
              AND te.start_timestamp < (%s::date + INTERVAL '1 day')
            ORDER BY te.start_timestamp, te.time_entry_id
            """,
            (user_id, project_ids, start_date, end_date),
        )
        return cursor.fetchall()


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


def custom_csv_response(entries, selected_fields, start_date, end_date):
    """Return selected detailed data as a CSV attachment."""
    labels = [CUSTOM_EXPORT_FIELDS[field]["label"] for field in selected_fields]
    rows = custom_export_rows(entries, selected_fields)

    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(labels)
    writer.writerows(rows)
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": (
                "attachment; filename="
                f"custom_report_{start_date}_to_{end_date}.csv"
            )
        },
    )


@bp.route("/export", methods=["GET", "POST"])
def export_timesheet():
    if not session.get("user_id"):
        flash("Please log in to export timesheets.", "danger")
        return redirect(url_for("auth.login"))

    user_id = session["user_id"]
    form_values = {
        "start_date": request.form.get("start_date", ""),
        "end_date": request.form.get("end_date", ""),
        "project_ids": request.form.getlist("project_ids"),
    }

    if request.method == "POST":
        start_date = request.form.get("start_date")
        end_date = request.form.get("end_date")
        project_ids_str = request.form.getlist("project_ids")

        if not project_ids_str:
            flash("You must select at least one project to generate an export.", "danger")
            return redirect(url_for("reports.export_timesheet"))

        try:
            project_ids = [int(project_id) for project_id in project_ids_str]
        except ValueError:
            flash("Invalid project selection data.", "danger")
            return redirect(url_for("reports.export_timesheet"))

        if not verify_user_projects(user_id, project_ids):
            flash(
                "Access denied. You attempted to export data for an unauthorized project.",
                "danger",
            )
            return redirect(url_for("reports.export_timesheet"))

        validation_error = validate_export_request(start_date, end_date)
        if validation_error:
            flash(validation_error, "danger")
            return redirect(url_for("reports.export_timesheet"))

        try:
            entries = get_csv_export_data(user_id, start_date, end_date, project_ids)
        except psycopg2.Error as error:
            flash(export_error_message(error), "danger")
            return redirect(url_for("reports.export_timesheet"))

        if request.form.get("action") == "preview":
            return render_template(
                "reports/export.html",
                projects=get_exportable_projects(user_id),
                form_values=form_values,
                preview_entries=entries,
            )

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "Start Timestamp",
                "End Timestamp",
                "Project Name",
                "Activity",
                "Description",
                "Duration",
                "Role",
            ]
        )
        for row in entries:
            writer.writerow([row[0], row[1], row[2], row[3], row[4], row[5], row[6]])

        return Response(
            output.getvalue(),
            mimetype="text/csv",
            headers={
                "Content-disposition": (
                    f"attachment; filename=timesheet_{start_date}_to_{end_date}.csv"
                )
            },
        )

    projects = get_exportable_projects(user_id)
    if request.method == "GET":
        form_values["project_ids"] = [str(project[0]) for project in projects]
    return render_template(
        "reports/export.html",
        projects=projects,
        form_values=form_values,
        preview_entries=None,
    )


def calculate_daily_totals(entries, period_start, period_end):
    """
    Calculate time spent per project per day, clipping entries to the selected
    period and splitting entries that cross midnight.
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


@bp.route("/visual", methods=["GET", "POST"])
def visual_overview():
    if not session.get("user_id"):
        flash("Please log in to view reports.", "warning")
        return redirect(url_for("auth.login"))

    user_id = session["user_id"]

    end_dt = datetime.now()
    start_dt = end_dt - timedelta(days=6)
    project_filter = "All"

    start_date_str = start_dt.strftime("%Y-%m-%d")
    end_date_str = end_dt.strftime("%Y-%m-%d")

    if request.method == "POST":
        start_date_str = request.form.get("start_date")
        end_date_str = request.form.get("end_date")
        project_filter = request.form.get("project_filter", "All")

        start_dt = datetime.strptime(start_date_str, "%Y-%m-%d")
        end_dt = datetime.strptime(end_date_str, "%Y-%m-%d")

        if end_dt < start_dt:
            flash("End date cannot be earlier than start date.", "danger")
            start_dt, end_dt = end_dt, start_dt
            start_date_str, end_date_str = end_date_str, start_date_str

    end_dt = end_dt.replace(hour=23, minute=59, second=59)

    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT t.start_timestamp, t.end_timestamp, p.name AS project_name
            FROM time_entries t
            JOIN projects p ON t.project_id = p.project_id
            WHERE t.user_id = %s
              AND t.start_timestamp < %s
              AND t.end_timestamp > %s
            """,
            (user_id, end_dt, start_dt),
        )
        entries = cursor.fetchall()

    daily_totals = calculate_daily_totals(entries, start_dt, end_dt)

    day_count = (end_dt.date() - start_dt.date()).days
    if day_count > 365:
        day_count = 365
        flash("Date range limited to 1 year for performance.", "info")

    all_days = [
        (start_dt.date() + timedelta(days=offset)).strftime("%Y-%m-%d")
        for offset in range(day_count + 1)
    ]
    all_projects = sorted(
        {project for day_data in daily_totals.values() for project in day_data}
    )

    chart_datasets = []
    for project in all_projects:
        if project_filter != "All" and project != project_filter:
            continue

        chart_datasets.append(
            {
                "label": project,
                "data": [
                    round(daily_totals.get(day, {}).get(project, 0.0), 2)
                    for day in all_days
                ],
            }
        )

    return render_template(
        "reports/visual_overview.html",
        start_date=start_date_str,
        end_date=end_date_str,
        labels=all_days,
        datasets=chart_datasets,
        all_projects=all_projects,
        project_filter=project_filter,
    )
