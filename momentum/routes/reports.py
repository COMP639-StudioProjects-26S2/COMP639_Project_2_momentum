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


@bp.get("/custom")
def custom_reporting():
    """Provide the Premium-only entry point for the Custom Reporting epic."""
    if not session.get("user_id"):
        flash("Please log in to access Custom Reporting.", "danger")
        return redirect(url_for("auth.login", next=request.path))

    # This check is intentionally on the route rather than only in navigation:
    # a Free or expired account must not be able to use this page by URL.
    # Unlike an authorisation failure, this is an upgrade opportunity, so show
    # the user a purposeful gate rather than the application's generic 403.
    tier = effective_subscription_tier(session["user_id"])
    if tier not in ("trial", "premium"):
        return render_template(
            "reports/custom_reporting.html",
            subscription_tier="free",
            feature_locked=True,
        )

    return render_template(
        "reports/custom_reporting.html",
        subscription_tier=tier,
        feature_locked=False,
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
