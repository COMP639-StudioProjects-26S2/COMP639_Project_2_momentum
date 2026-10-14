"""Reporting routes for exports and visual overviews."""

import csv
import io
import json
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, timedelta

import psycopg2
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

from ..db import (
    get_csv_export_data,
    get_db,
    get_exportable_projects,
    export_error_message,
    validate_export_request,
    verify_user_projects,
)
from ..project_hierarchy import (
    expand_accessible_project_ids,
    include_subprojects_requested,
)


bp = Blueprint("reports", __name__, url_prefix="/reports")


# Field identifiers, labels and data positions are controlled here rather than
# accepted from the request.  This keeps both the SQL and output schemas on a
# small, auditable allowlist.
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
    available_labels = (
        projects[0][3]
        if projects and len(projects[0]) > 3 and isinstance(projects[0][3], list)
        else []
    )
    form_values = {
        "start_date": request.form.get("start_date", ""),
        "end_date": request.form.get("end_date", ""),
        "project_ids": request.form.getlist("project_ids"),
        "fields": request.form.getlist("fields"),
        "summarisation": request.form.get("summarisation", "detailed"),
        "group_by": request.form.getlist("group_by"),
        "export_format": request.form.get("export_format", "csv"),
        "label_ids": request.form.getlist("label_ids"),
        "include_subprojects": include_subprojects_requested(request.form),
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
                available_labels=available_labels,
                form_values=form_values,
                errors=errors,
                preview_entries=None,
                export_fields=CUSTOM_EXPORT_FIELDS,
            ), 400

        report_projects = selected_projects
        if form_values["include_subprojects"]:
            report_projects = expand_accessible_project_ids(user_id, selected_projects)
        entries = get_custom_export_data(
            user_id, report_projects, start_date, end_date, form_values["label_ids"]
        )
        if form_values["summarisation"] == "daily":
            output_fields, output_rows = summarise_custom_export_data(
                entries, form_values["group_by"]
            )
        else:
            output_fields = selected_custom_export_fields(form_values["fields"])
            output_rows = custom_export_rows(entries, output_fields)

        if request.form.get("action") == "preview":
            return render_template(
                "reports/custom_reporting.html",
                subscription_tier=tier,
                projects=projects,
                available_labels=available_labels,
                form_values=form_values,
                errors=[],
                preview_entries=output_rows,
                export_fields=CUSTOM_EXPORT_FIELDS,
                selected_fields=output_fields,
                output_labels=custom_output_labels(output_fields),
            )

        if form_values["export_format"] == "json":
            return custom_json_response(
                output_rows,
                output_fields,
                start_date,
                end_date,
                form_values["summarisation"],
                form_values["group_by"],
                report_projects,
            )

        return custom_csv_response(output_rows, output_fields, start_date, end_date)

    return render_template(
        "reports/custom_reporting.html",
        subscription_tier=tier,
        projects=projects,
        available_labels=available_labels,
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
            SELECT p.project_id,
                   COALESCE(accessible_project_path(p.project_id, pm.user_id), p.name),
                   p.archived_at IS NOT NULL AS is_archived,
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
            WHERE pm.user_id = %s AND pm.role IN ('owner', 'collaborator')
            ORDER BY p.archived_at IS NOT NULL, LOWER(p.name), p.project_id
            """,
            (user_id, user_id),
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
              AND pm.project_id = ANY(%s::bigint[])
            """,
            (user_id, project_ids),
        )
        return cursor.fetchone()[0] == len(set(project_ids))


def valid_custom_export_labels(user_id, label_ids):
    """Ensure label filters name only labels owned by the signed-in user."""
    if not label_ids:
        return True
    try:
        selected = [int(value) for value in label_ids]
    except (TypeError, ValueError):
        return False
    if len(selected) != len(set(selected)):
        return False
    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT COUNT(*) FROM labels WHERE user_id = %s AND label_id = ANY(%s::bigint[])",
            (user_id, selected),
        )
        return cursor.fetchone()[0] == len(selected)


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

    if not valid_custom_export_labels(user_id, form_values.get("label_ids", [])):
        errors.append("Choose labels from your personal label list.")

    start_date = end_date = None
    try:
        start_date = datetime.strptime(form_values["start_date"], "%Y-%m-%d").date()
        end_date = datetime.strptime(form_values["end_date"], "%Y-%m-%d").date()
    except ValueError:
        errors.append("Enter a valid start date and end date.")
    else:
        if end_date < start_date:
            errors.append("End date cannot be earlier than start date.")

    summarisation = form_values.get("summarisation", "detailed")
    if summarisation not in CUSTOM_SUMMARISATIONS:
        errors.append("Choose a supported custom report summarisation.")

    group_by = form_values.get("group_by", [])
    if any(field not in CUSTOM_SUMMARY_GROUPS for field in group_by):
        errors.append("Choose grouping fields from the available summary fields.")

    if summarisation == "detailed":
        selected_fields = form_values.get("fields", [])
        if not selected_fields:
            errors.append("Select at least one field for the custom export.")
        elif any(field not in CUSTOM_EXPORT_FIELDS for field in selected_fields):
            errors.append("Choose fields from the available custom export fields.")

    if form_values.get("export_format", "csv") not in CUSTOM_EXPORT_FORMATS:
        errors.append("Choose CSV or JSON as the custom export format.")

    return errors, project_ids, start_date, end_date


def get_custom_export_data(user_id, project_ids, start_date, end_date, label_ids=None):
    """Fetch only the signed-in user's selected project data, inclusively."""
    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT
                COALESCE(accessible_project_path(p.project_id, te.user_id), p.name),
                u.username,
                to_char(te.start_timestamp, 'YYYY-MM-DD HH24:MI:SS'),
                to_char(te.end_timestamp, 'YYYY-MM-DD HH24:MI:SS'),
                te.activity,
                te.description,
                ROUND((EXTRACT(EPOCH FROM (te.end_timestamp - te.start_timestamp))
                    / 3600.0)::numeric, 2)::text,
                COALESCE(
                    (
                        SELECT string_agg(l.name, ', ' ORDER BY LOWER(l.name), l.label_id)
                        FROM time_entry_labels AS tel
                        INNER JOIN labels AS l ON l.label_id = tel.label_id
                        WHERE tel.time_entry_id = te.time_entry_id
                    ),
                    ''
                ) AS labels
            FROM time_entries AS te
            INNER JOIN projects AS p ON p.project_id = te.project_id
            INNER JOIN users AS u ON u.user_id = te.user_id
            WHERE te.user_id = %s
              AND te.project_id = ANY(%s::bigint[])
              AND te.start_timestamp >= %s
              AND te.start_timestamp < (%s::date + INTERVAL '1 day')
              AND (
                    COALESCE(array_length(%s::bigint[], 1), 0) = 0
                    OR EXISTS (
                        SELECT 1
                        FROM time_entry_labels AS selected_labels
                        WHERE selected_labels.time_entry_id = te.time_entry_id
                          AND selected_labels.label_id = ANY(%s::bigint[])
                    )
              )
            ORDER BY te.start_timestamp, te.time_entry_id
            """,
            (user_id, project_ids, start_date, end_date, label_ids or [], label_ids or []),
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
    labels.update(
        {key: field["label"] for key, field in CUSTOM_EXPORT_FIELDS.items()}
    )
    return [labels[field] for field in selected_fields]


def custom_csv_response(rows, selected_fields, start_date, end_date):
    """Return selected detailed or summarised data as a CSV attachment."""
    labels = custom_output_labels(selected_fields)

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


def custom_json_response(
    rows,
    selected_fields,
    start_date,
    end_date,
    summarisation,
    submitted_groups,
    project_ids,
):
    """Return selected detailed or summarised data as a JSON attachment."""
    records = [
        {
            field: json_export_value(field, value)
            for field, value in zip(selected_fields, row)
        }
        for row in rows
    ]
    groups = [
        field for field in CUSTOM_SUMMARY_GROUPS if field in submitted_groups
    ]
    payload = {
        "report": {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "project_ids": project_ids,
            "summarisation": summarisation,
            "group_by": groups if summarisation == "daily" else [],
            "fields": selected_fields,
            "duration_unit": "decimal_hours",
        },
        "data": records,
    }
    return Response(
        json.dumps(payload, ensure_ascii=False, indent=2),
        content_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": (
                "attachment; filename="
                f"custom_report_{start_date}_to_{end_date}.json"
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
        "include_subprojects": include_subprojects_requested(request.form),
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

        report_project_ids = project_ids
        if form_values["include_subprojects"]:
            report_project_ids = expand_accessible_project_ids(user_id, project_ids)
        try:
            entries = get_csv_export_data(user_id, start_date, end_date, report_project_ids)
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
            SELECT t.start_timestamp, t.end_timestamp,
                   COALESCE(accessible_project_path(p.project_id, t.user_id), p.name)
                       AS project_name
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
