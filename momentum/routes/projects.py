"""Project creation, access, membership and cover-image routes."""

import csv
from datetime import datetime, timedelta
from functools import wraps
from io import StringIO
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg2
from flask import (
    abort,
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    Response,
    send_from_directory,
    session,
    url_for,
)

from ..db import assert_export_allowed, export_error_message, get_db, validate_export_request
from ..achievements import award_achievements, queue_achievement_notifications
from ..project_cover_storage import remove_project_cover_file
from ..project_access import LEAVABLE_ROLES, OWNER_ROLE
from ..metric_values import ENTRY_METRIC_VALUES_SQL, metric_values_from_row


# Group all project-related routes under the /projects URL prefix.
bp = Blueprint("projects", __name__, url_prefix="/projects")
LOCAL_TIME_ZONE = ZoneInfo("Pacific/Auckland")
FREE_MEMBER_LIMIT_MESSAGE = (
    "You have reached the Free plan limit of five other project members. "
    "Remove a member or cancel a pending invitation before adding another one, "
    "or use a Trial/Premium plan."
)


def member_limit_error_message(error):
    """Keep the intentional membership-limit error clear and safe to show."""
    message = getattr(getattr(error, "diag", None), "message_primary", None)
    if message == FREE_MEMBER_LIMIT_MESSAGE:
        return message
    return "Unable to add this member. Please try again."


def login_required(view):
    """Require the login session supplied by the authentication feature."""

    @wraps(view)
    def wrapped_view(**kwargs):
        if session.get("user_id") is None:
            return redirect(f"/login?next={request.path}")
        return view(**kwargs)

    return wrapped_view


def project_from_row(row):
    """Convert a membership query row into template-friendly values."""
    return {
        "project_id": row[0],
        "name": row[1],
        "role": str(row[2]).lower(),
        # Earlier story tests use the original three-column row shape.
        "cover_image_path": row[3] if len(row) > 3 else None,
        "archived_at": row[4] if len(row) > 4 else None,
        "is_archived": bool(row[4]) if len(row) > 4 else False,
        "parent_project_id": row[5] if len(row) > 5 else None,
        # SCRUM-42 owns the link, while the destination view is supplied by
        # the project details/time-tracker feature.
        "details_url": f"/projects/{row[0]}",
        "members_url": url_for("projects.project_members", project_id=row[0]),
        "add_member_url": url_for(
            "projects.add_project_member", project_id=row[0]
        ),
    }


def project_collection_tree(projects):
    """Nest accessible projects beneath their accessible parent projects."""
    projects_by_id = {project["project_id"]: project for project in projects}
    roots = []
    for project in projects:
        project["children"] = []
    for project in projects:
        parent = projects_by_id.get(project.get("parent_project_id"))
        if parent is None or parent is project:
            roots.append(project)
        else:
            parent["children"].append(project)
    return roots


@bp.get("")
@bp.get("/")
@login_required
def project_list():
    """Show every project the current user can access."""
    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT p.project_id, p.name, pm.role, p.cover_image_path,
                   p.archived_at, p.parent_project_id
            FROM projects AS p
            INNER JOIN project_members AS pm
                ON pm.project_id = p.project_id
            WHERE pm.user_id = %s
            ORDER BY
                CASE pm.role
                    WHEN 'owner' THEN 1
                    WHEN 'collaborator' THEN 2
                    ELSE 3
                END,
                LOWER(p.name),
                p.project_id
            """,
            (session["user_id"],),
        )
        projects = [project_from_row(row) for row in cursor.fetchall()]

    project_groups = (
        {
            "heading": "Projects I own",
            "projects": project_collection_tree(
                [project for project in projects if project["role"] == "owner"]
            ),
            "count": sum(project["role"] == "owner" for project in projects),
        },
        {
            "heading": "Projects I collaborate on",
            "projects": project_collection_tree([
                project for project in projects if project["role"] == "collaborator"
            ]),
            "count": sum(project["role"] == "collaborator" for project in projects),
        },
        {
            "heading": "Projects I can view",
            "projects": project_collection_tree(
                [project for project in projects if project["role"] == "viewer"]
            ),
            "count": sum(project["role"] == "viewer" for project in projects),
        },
    )
    return render_template(
        "projects/project_list.html",
        projects=projects,
        project_groups=project_groups,
    )


def accessible_project(cursor, project_id):
    """Return the project only if the current user is one of its members."""
    cursor.execute(
        """
        SELECT
            p.project_id,
            p.name,
            pm.role,
            p.description,
            p.cover_image_path,
            p.created_at,
            p.archived_at,
            p.parent_project_id,
            COALESCE(accessible_project_path(p.project_id, pm.user_id), p.name)
        FROM projects AS p
        INNER JOIN project_members AS pm ON pm.project_id = p.project_id
        WHERE p.project_id = %s AND pm.user_id = %s
        """,
        (project_id, session["user_id"]),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return {
        "project_id": row[0],
        "name": row[1],
        "current_user_role": str(row[2]).lower(),
        "description": row[3] if len(row) > 3 else None,
        "cover_image_path": row[4] if len(row) > 4 else None,
        "created_at": row[5] if len(row) > 5 else None,
        "archived_at": row[6] if len(row) > 6 else None,
        "is_archived": bool(row[6]) if len(row) > 6 else False,
        "parent_project_id": row[7] if len(row) > 7 else None,
        "project_path": row[8] if len(row) > 8 else row[1],
    }


def project_hierarchy_display(cursor, project_id):
    """Return the accessible breadcrumb path and directly accessible children."""
    cursor.execute(
        """
        WITH RECURSIVE path AS (
            SELECT project_id, name, parent_project_id, 0 AS distance
            FROM projects WHERE project_id = %s
            UNION ALL
            SELECT p.project_id, p.name, p.parent_project_id, path.distance + 1
            FROM projects AS p
            INNER JOIN path ON p.project_id = path.parent_project_id
        )
        SELECT path.project_id, path.name
        FROM path
        INNER JOIN project_members AS pm ON pm.project_id = path.project_id
        WHERE pm.user_id = %s
        ORDER BY path.distance DESC
        """,
        (project_id, session["user_id"]),
    )
    project_path = [
        {"project_id": row[0], "name": row[1]} for row in cursor.fetchall()
    ]
    cursor.execute(
        """
        SELECT p.project_id, p.name, pm.role, p.archived_at
        FROM projects AS p
        INNER JOIN project_members AS pm ON pm.project_id = p.project_id
        WHERE p.parent_project_id = %s AND pm.user_id = %s
        ORDER BY LOWER(p.name), p.project_id
        """,
        (project_id, session["user_id"]),
    )
    children = [
        {
            "project_id": row[0],
            "name": row[1],
            "role": str(row[2]).lower(),
            "is_archived": bool(row[3]),
        }
        for row in cursor.fetchall()
    ]
    return project_path, children


def hierarchy_form_options(cursor, user_id, current_project_id=None):
    """Return subscription state and accessible projects eligible for selection."""
    cursor.execute("SELECT subscription_tier_at(%s)", (user_id,))
    tier_row = cursor.fetchone()
    tier = str(tier_row[0]).lower() if tier_row else "free"
    cursor.execute(
        """
        SELECT p.project_id, p.name
        FROM projects AS p
        INNER JOIN project_members AS pm ON pm.project_id = p.project_id
        WHERE pm.user_id = %s
          AND (%s IS NULL OR p.project_id <> %s)
        ORDER BY LOWER(p.name), p.project_id
        """,
        (user_id, current_project_id, current_project_id),
    )
    return tier in {"trial", "premium"}, [
        {"project_id": row[0], "name": row[1]} for row in cursor.fetchall()
    ]


def parse_parent_project_id(form, errors):
    """Parse the optional hierarchy parent submitted by a project form."""
    raw_value = form.get("parent_project_id", "").strip()
    if not raw_value:
        return None
    try:
        value = int(raw_value)
    except ValueError:
        errors.append("Select a valid parent project.")
        return None
    if value <= 0:
        errors.append("Select a valid parent project.")
        return None
    return value


def validate_parent_choice(cursor, user_id, parent_project_id, can_nest, errors):
    """Ensure a requested parent is accessible and nesting is currently enabled."""
    if parent_project_id is None:
        return
    if not can_nest:
        errors.append(
            "An active Trial or Premium subscription is required to create a sub-project."
        )
        return
    cursor.execute(
        """
        SELECT 1 FROM project_members
        WHERE project_id = %s AND user_id = %s
        """,
        (parent_project_id, user_id),
    )
    if cursor.fetchone() is None:
        errors.append("Select a parent project you can access.")


def hierarchy_error_message(error):
    """Translate intentional database hierarchy errors into safe form feedback."""
    text = str(error)
    for message in (
        "An active Trial or Premium subscription is required to create a sub-project",
        "The parent project must be accessible to the project owner",
        "Project hierarchy cannot contain a cycle",
        "Project hierarchy cannot be more than four levels",
        "A project cannot be its own parent",
    ):
        if message in text:
            return message + "."
    return None


def _display_timestamp(value):
    """Return an Auckland-local, reader-friendly timestamp for project pages."""
    if hasattr(value, "strftime"):
        if getattr(value, "tzinfo", None) is not None:
            value = value.astimezone(LOCAL_TIME_ZONE)
        return value.strftime("%d %b %Y, %H:%M")
    return str(value)


def all_project_time_entries(cursor, project_id):
    """Load every historical entry without requiring current membership."""
    cursor.execute(
        f"""
        SELECT
            te.time_entry_id,
            u.user_id,
            u.username,
            te.start_timestamp,
            te.end_timestamp,
            te.activity,
            te.description,
            {ENTRY_METRIC_VALUES_SQL} AS metric_values
        FROM time_entries AS te
        INNER JOIN users AS u ON u.user_id = te.user_id
        WHERE te.project_id = %s
        ORDER BY te.start_timestamp DESC, te.time_entry_id DESC
        """,
        (project_id,),
    )

    entries = []
    now = datetime.now(LOCAL_TIME_ZONE)
    for row in cursor.fetchall():
        start_value = (
            row[3].replace(tzinfo=LOCAL_TIME_ZONE)
            if row[3].tzinfo is None
            else row[3].astimezone(LOCAL_TIME_ZONE)
        )
        end_value = (
            row[4].replace(tzinfo=LOCAL_TIME_ZONE)
            if row[4].tzinfo is None
            else row[4].astimezone(LOCAL_TIME_ZONE)
        )
        duration_hours = (row[4] - row[3]).total_seconds() / 3600
        entries.append(
            {
                "time_entry_id": row[0],
                "user_id": row[1],
                "username": row[2],
                "start_timestamp": _display_timestamp(row[3]),
                "end_timestamp": _display_timestamp(row[4]),
                "activity": row[5],
                "description": row[6],
                "metric_values": metric_values_from_row(row),
                "duration_hours": f"{duration_hours:.2f}",
                "can_finish": start_value < now < end_value,
            }
        )
    return entries


def render_project_overview(
    project_id,
    missing_status=403,
    cover_image_errors=(),
    status_code=200,
):
    """Render the canonical private project page with all time entries."""
    connection = get_db()
    with connection.cursor() as cursor:
        project = accessible_project(cursor, project_id)
        if project is None:
            abort(missing_status)
        entries = all_project_time_entries(cursor, project_id)
        try:
            project_path, child_projects = project_hierarchy_display(cursor, project_id)
        except (IndexError, StopIteration, TypeError, ValueError):
            # Some legacy/custom database adapters may not yet expose the new
            # hierarchy result shape; the project itself must remain usable.
            project_path, child_projects = [], []

    from .time_entries import most_recent_eligible_entry, user_time_zone, display_timestamp

    quick_update_now = datetime.now(user_time_zone())
    latest = None
    if (not project.get("is_archived")
        and project["current_user_role"].lower() in ("owner", "collaborator")
        and any(
            entry["user_id"] == session["user_id"] for entry in entries
        )
    ):
        latest = most_recent_eligible_entry(connection, session["user_id"], quick_update_now)
    for entry in entries:
        entry["can_quick_update"] = bool(
            latest and latest[0] == entry["time_entry_id"]
            and entry["user_id"] == session["user_id"]
        )
        if entry["can_quick_update"]:
            entry["project_name"] = project["name"]
            entry["quick_update_start"] = display_timestamp(latest[3])
            entry["quick_update_end"] = display_timestamp(latest[4])

    return (
        render_template(
            "projects/detail.html",
            project=project,
            project_role=project["current_user_role"],
            entries=entries,
            cover_image_errors=cover_image_errors,
            quick_update_now=quick_update_now.strftime('%Y-%m-%dT%H:%M:%S'),
            quick_update_timezone=str(user_time_zone()),
            project_path=project_path,
            child_projects=child_projects,
            maximum_cover_image_mb=current_app.config[
                "PROJECT_COVER_IMAGE_MAX_BYTES"
            ]
            // (1024 * 1024),
        ),
        status_code,
    )


@bp.get("/<int:project_id>/activity-report")
@login_required
def project_activity_report(project_id):
    """Show the current user's time on one project grouped by activity."""
    connection = get_db()

    with connection.cursor() as cursor:
        project = accessible_project(cursor, project_id)

        # AC7: Non-members and Viewers cannot access this report.
        if project is None:
            abort(403)

        role = project["current_user_role"]
        if role not in {"owner", "collaborator"}:
            abort(403)

        cursor.execute(
            """
            SELECT
                te.activity,
                SUM(
                    EXTRACT(
                        EPOCH FROM (
                            te.end_timestamp - te.start_timestamp
                        )
                    )
                ) AS total_seconds
            FROM time_entries AS te
            WHERE te.project_id = %s
              AND te.user_id = %s
            GROUP BY te.activity
            ORDER BY LOWER(te.activity)
            """,
            (project_id, session["user_id"]),
        )
        rows = cursor.fetchall()

    activities = []
    total_seconds = 0.0

    for activity, activity_seconds in rows:
        seconds = float(activity_seconds or 0)
        total_seconds += seconds
        activities.append(
            {
                "name": activity,
                "total_hours": f"{seconds / 3600:.2f}",
            }
        )

    return render_template(
        "projects/activity_report.html",
        project=project,
        activities=activities,
        total_hours=f"{total_seconds / 3600:.2f}",
    )


@bp.get("/<int:project_id>")
@login_required
def view_project(project_id):
    """Show a private project and its complete historical time entries."""
    return render_project_overview(project_id, missing_status=403)


@bp.get("/<int:project_id>/leaderboard")
@login_required
def project_leaderboard(project_id):
    """Rank current project members by project-attributed achievements."""
    connection = get_db()
    with connection.cursor() as cursor:
        project = accessible_project(cursor, project_id)
        if project is None:
            abort(403)

        cursor.execute(
            """
            SELECT
                u.user_id,
                u.username,
                u.first_name,
                u.last_name,
                pm.role,
                COALESCE(SUM(ad.points), 0)::INTEGER AS achievement_points,
                COUNT(ua.achievement_id)::INTEGER AS achievement_count,
                MIN(ua.unlocked_at) AS first_achievement_at
            FROM project_members AS pm
            INNER JOIN users AS u ON u.user_id = pm.user_id
            LEFT JOIN user_achievements AS ua
              ON ua.user_id = pm.user_id
             AND ua.project_id = pm.project_id
             AND ua.unlocked_at IS NOT NULL
            LEFT JOIN achievement_definitions AS ad
              ON ad.achievement_id = ua.achievement_id
            WHERE pm.project_id = %s
            GROUP BY u.user_id, u.username, u.first_name, u.last_name, pm.role
            ORDER BY
                achievement_points DESC,
                achievement_count DESC,
                first_achievement_at ASC NULLS LAST,
                LOWER(u.username),
                u.user_id
            """,
            (project_id,),
        )
        rows = cursor.fetchall()

    leaderboard = [
        {
            "rank": rank,
            "user_id": row[0],
            "username": row[1],
            "display_name": " ".join(
                value for value in (row[2], row[3]) if value
            ) or row[1],
            "role": str(row[4]).lower(),
            "points": row[5],
            "achievement_count": row[6],
            "first_achievement_at": row[7],
            "is_current_user": row[0] == session["user_id"],
        }
        for rank, row in enumerate(rows, start=1)
    ]

    return render_template(
        "projects/leaderboard.html",
        project=project,
        project_role=project["current_user_role"],
        leaderboard=leaderboard,
    )


def _parse_export_timestamp(value, label, errors):
    """Parse a browser datetime-local value in New Zealand local time."""
    if not value:
        errors.append(f"Enter a {label.lower()}.")
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        errors.append(f"Enter a valid {label.lower()}.")
        return None

    # datetime-local has no timezone component. Treat it as the same local
    # timezone used by Momentum when time entries are recorded and displayed.
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=LOCAL_TIME_ZONE)
    else:
        parsed = parsed.astimezone(LOCAL_TIME_ZONE)
    return parsed


def _export_timestamp(value):
    """Format an exported timestamp exactly as yyyy-mm-dd hh:mm:ss."""
    if getattr(value, "tzinfo", None) is not None:
        value = value.astimezone(LOCAL_TIME_ZONE)
    return value.strftime("%Y-%m-%d %H:%M:%S")


def _build_project_csv(project_name, rows):
    """Return an RFC-compatible CSV string for historical project entries."""
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(
        [
            "Start Timestamp",
            "End Timestamp",
            "Project Name",
            "User",
            "Activity",
            "Description",
            "Duration",
        ]
    )

    for row in rows:
        start_timestamp, end_timestamp, username, activity, description = row
        duration_hours = (end_timestamp - start_timestamp).total_seconds() / 3600
        writer.writerow(
            [
                _export_timestamp(start_timestamp),
                _export_timestamp(end_timestamp),
                project_name,
                username,
                activity,
                description or "",
                f"{duration_hours:.2f}",
            ]
        )
    return output.getvalue()


def _display_project_export_rows(project_name, rows):
    """Format project export rows for the on-page preview."""
    return [
        {
            "start_timestamp": _export_timestamp(start),
            "end_timestamp": _export_timestamp(end),
            "project_name": project_name,
            "username": username,
            "activity": activity,
            "description": description or "",
            "duration": f"{(end - start).total_seconds() / 3600:.2f}",
        }
        for start, end, username, activity, description in rows
    ]


@bp.route("/<int:project_id>/export", methods=("GET", "POST"))
@login_required
def export_project_entries(project_id):
    """Export all matching historical project entries for a current member."""
    connection = get_db()

    with connection.cursor() as cursor:
        # Security check comes first. Owners, collaborators and viewers are all
        # current members; former members and unrelated users receive no data.
        project = accessible_project(cursor, project_id)
        if project is None:
            abort(403)

        form = {
            "start_timestamp": request.form.get("start_timestamp", "").strip(),
            "end_timestamp": request.form.get("end_timestamp", "").strip(),
        }
        errors = []

        if request.method == "GET":
            return render_template(
                "projects/export.html", project=project, form=form, errors=errors,
                preview_entries=None,
            )

        start_timestamp = _parse_export_timestamp(
            form["start_timestamp"], "Start timestamp", errors
        )
        end_timestamp = _parse_export_timestamp(
            form["end_timestamp"], "End timestamp", errors
        )

        if start_timestamp and end_timestamp and end_timestamp < start_timestamp:
            errors.append(
                "End timestamp cannot be earlier than the start timestamp. "
                "Correct the export period and try again."
            )

        if errors:
            return (
                render_template(
                    "projects/export.html",
                    project=project,
                    form=form,
                    errors=errors,
                    preview_entries=None,
                ),
                400,
            )

        validation_error = validate_export_request(
            start_timestamp.date(), end_timestamp.date()
        )
        if validation_error:
            errors.append(validation_error)
            return (
                render_template(
                    "projects/export.html",
                    project=project,
                    form=form,
                    errors=errors,
                    preview_entries=None,
                ),
                400,
            )

        try:
            assert_export_allowed(
                connection,
                session["user_id"],
                [project_id],
                start_timestamp.date(),
                end_timestamp.date(),
            )
        except psycopg2.Error as error:
            connection.rollback()
            errors.append(export_error_message(error))
            return (
                render_template(
                    "projects/export.html",
                    project=project,
                    form=form,
                    errors=errors,
                    preview_entries=None,
                ),
                400,
            )

        # Do not join project_members here. Historical entries created by users
        # who later left the project must remain exportable. The users table is
        # retained by the time_entries foreign key, so usernames stay available.
        # CMP2-31: export recorded time_entries only. A task's current state
        # must not hide its previously recorded sessions or add planning rows.
        cursor.execute(
            """
            SELECT
                te.start_timestamp,
                te.end_timestamp,
                u.username,
                te.activity,
                te.description
            FROM time_entries AS te
            INNER JOIN users AS u ON u.user_id = te.user_id
            WHERE te.project_id = %s
              AND te.start_timestamp >= %s
              AND te.end_timestamp <= %s
            ORDER BY te.start_timestamp ASC, te.time_entry_id ASC
            """,
            (project_id, start_timestamp, end_timestamp),
        )
        rows = cursor.fetchall()

    project_path = project.get("project_path", project["name"])
    if request.form.get("action") == "preview":
        return render_template(
            "projects/export.html",
            project=project,
            form=form,
            errors=[],
            preview_entries=_display_project_export_rows(project_path, rows),
        )

    csv_text = _build_project_csv(project_path, rows)
    filename = f"project-{project_id}-entries.csv"
    return Response(
        csv_text,
        status=200,
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def current_members(cursor, project_id):
    """Load the project's current members without exposing unrelated users."""
    cursor.execute(
        """
        SELECT u.user_id, u.username, u.email, pm.role, pm.joined_at,
               EXISTS (
                   SELECT 1 FROM project_member_grants g
                   WHERE g.project_id = pm.project_id
                     AND g.user_id = pm.user_id
                     AND g.source_project_id = g.project_id
               ) AS has_direct_access,
               EXISTS (
                   SELECT 1 FROM project_member_grants g
                   WHERE g.project_id = pm.project_id
                     AND g.user_id = pm.user_id
                     AND g.source_project_id <> g.project_id
               ) AS has_inherited_access
        FROM project_members AS pm
        INNER JOIN users AS u ON u.user_id = pm.user_id
        WHERE pm.project_id = %s
        ORDER BY
            CASE pm.role
                WHEN 'owner' THEN 1
                WHEN 'collaborator' THEN 2
                ELSE 3
            END,
            LOWER(u.username),
            u.user_id
        """,
        (project_id,),
    )
    members = []
    for row in cursor.fetchall():
        # Older story tests supplied the original three-column result. Keep
        # accepting that shape while the production query returns email and
        # joined_at as well.
        if len(row) >= 5:
            email, role, joined_at = row[2], row[3], row[4]
        else:
            email, role, joined_at = None, row[2], None
        members.append(
            {
                "user_id": row[0],
                "username": row[1],
                "email": email,
                "role": str(role).lower(),
                "joined_at": joined_at,
                "has_direct_access": bool(row[5]) if len(row) > 5 else True,
                "has_inherited_access": bool(row[6]) if len(row) > 6 else False,
            }
        )
    return members


def owner_project(cursor, project_id):
    """Return project details only when the current user is its Owner."""
    cursor.execute(
        """
        SELECT p.project_id, p.name, p.description, p.cover_image_path, p.archived_at,
               p.parent_project_id
        FROM projects AS p
        INNER JOIN project_members AS pm ON pm.project_id = p.project_id
        WHERE p.project_id = %s
          AND pm.user_id = %s
          AND pm.role = 'owner'
        """,
        (project_id, session["user_id"]),
    )
    row = cursor.fetchone()

    # Collaborators, Viewers and non-members must not receive project details.
    if row is None:
        return None
    return {
        "project_id": row[0],
        "name": row[1],
        # Legacy tests used the third column for either description or cover.
        # Production rows now include both optional fields explicitly.
        "description": row[2] if len(row) > 2 else None,
        "cover_image_path": (
            row[3] if len(row) > 3 else row[2] if len(row) > 2 else None
        ),
        "archived_at": row[4] if len(row) > 4 else None,
        "is_archived": bool(row[4]) if len(row) > 4 else False,
        "parent_project_id": row[5] if len(row) > 5 else None,
    }


def _detect_image_extension(data):
    """Identify supported image bytes without trusting the uploaded filename."""
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def _validate_project_cover(upload):
    """Return validated image bytes and extension, or user-facing errors."""
    if upload is None or not upload.filename:
        return None, None, ["Choose a JPEG, PNG, or WebP image to upload."]

    maximum_bytes = current_app.config["PROJECT_COVER_IMAGE_MAX_BYTES"]
    try:
        data = upload.stream.read(maximum_bytes + 1)
    finally:
        upload.close()
    if len(data) > maximum_bytes:
        return None, None, ["Project cover image must be 5 MB or smaller."]

    extension = _detect_image_extension(data)
    if extension is None:
        return None, None, ["Choose a valid JPEG, PNG, or WebP image."]
    return data, extension, []


def _project_cover_upload_directory():
    """Return the configured private directory for project cover files."""
    return Path(current_app.config["PROJECT_COVER_IMAGE_UPLOAD_DIR"])


def _remove_project_cover_file(filename):
    """Remove a newly written cover after a failed database transaction."""
    if not filename or Path(filename).name != filename:
        return
    try:
        (_project_cover_upload_directory() / filename).unlink()
    except FileNotFoundError:
        pass
    except OSError:
        current_app.logger.warning("Could not remove project cover %s", filename)


@bp.get("/<int:project_id>/cover-image")
@login_required
def project_cover_image(project_id):
    """Serve a cover image only to a current member of that project."""
    connection = get_db()
    with connection.cursor() as cursor:
        project = accessible_project(cursor, project_id)

    if project is None or not project["cover_image_path"]:
        abort(404)
    filename = project["cover_image_path"]
    if Path(filename).name != filename:
        abort(404)
    return send_from_directory(
        _project_cover_upload_directory(), filename, max_age=0
    )


@bp.post("/<int:project_id>/cover-image")
@login_required
def upload_project_cover_image(project_id):
    """Allow only the current Owner to add the project's first cover image."""
    connection = get_db()
    with connection.cursor() as cursor:
        project = owner_project(cursor, project_id)
    if project is None:
        abort(403)

    # Replacing an existing image belongs to SCRUM-46. Refuse it here so a
    # direct request cannot accidentally overwrite the current cover.
    if project["cover_image_path"]:
        return render_project_overview(
            project_id,
            cover_image_errors=(
                "This project already has a cover image. Use the replace feature instead.",
            ),
            status_code=409,
        )

    image_data, extension, errors = _validate_project_cover(
        request.files.get("cover_image")
    )
    if errors:
        return render_project_overview(
            project_id,
            cover_image_errors=errors,
            status_code=400,
        )

    filename = f"{uuid4().hex}{extension}"
    try:
        _project_cover_upload_directory().mkdir(parents=True, exist_ok=True)
        (_project_cover_upload_directory() / filename).write_bytes(image_data)
    except OSError:
        _remove_project_cover_file(filename)
        return render_project_overview(
            project_id,
            cover_image_errors=(
                "The project cover image could not be saved. Try again.",
            ),
            status_code=500,
        )

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE projects
                SET cover_image_path = %s
                WHERE project_id = %s
                """,
                (filename, project_id),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        _remove_project_cover_file(filename)
        raise

    flash("Project cover image uploaded successfully.", "success")
    return redirect(url_for("projects.view_project", project_id=project_id))

@bp.route("/<int:project_id>/delete", methods=("GET", "POST"))
@login_required
def delete_project(project_id):
    """Allow only the Owner to permanently delete an unused project."""
    connection = get_db()

    with connection.cursor() as cursor:
        # AC6: Check ownership on the server, not only through the button.
        project = owner_project(cursor, project_id)
        if project is None:
            abort(403)

        # AC5: Entries from every user make the project ineligible.
        cursor.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM time_entries
                WHERE project_id = %s
            )
            """,
            (project_id,),
        )
        has_time_entries = cursor.fetchone()[0]

        # AC1 and AC4: GET only displays confirmation and changes nothing.
        if request.method == "GET":
            return render_template(
                "projects/delete.html",
                project=project,
                has_time_entries=has_time_entries,
            )

        # Only the confirmation form is allowed to request deletion.
        if request.form.get("confirm_delete") != "yes":
            flash("Project deletion was cancelled.", "info")
            return redirect(
                url_for("projects.view_project", project_id=project_id)
            )

        if has_time_entries:
            flash(
                "Projects containing tracked time cannot be deleted.",
                "warning",
            )
            return redirect(
                url_for("projects.view_project", project_id=project_id)
            )

        # Check again inside the DELETE statement in case an entry was added
        # after the confirmation page was originally displayed.
        cursor.execute(
            """
            DELETE FROM projects AS p
            WHERE p.project_id = %s
              AND NOT EXISTS (
                  SELECT 1
                  FROM time_entries AS te
                  WHERE te.project_id = p.project_id
              )
            RETURNING p.project_id
            """,
            (project_id,),
        )
        deleted_project = cursor.fetchone()

    if deleted_project is None:
        connection.rollback()
        flash(
            "Projects containing tracked time cannot be deleted.",
            "warning",
        )
        return redirect(
            url_for("projects.view_project", project_id=project_id)
        )

    # Deleting the project automatically deletes its memberships because the
    # database foreign key uses ON DELETE CASCADE.
    connection.commit()

    # AC2: Remove the physical cover file after the database deletion succeeds.
    remove_project_cover_file(project["cover_image_path"])

    flash(f'{project["name"]} was permanently deleted.', "success")
    return redirect(url_for("projects.project_list"))



@bp.post("/<int:project_id>/cover-image/replace")
@login_required
def replace_project_cover_image(project_id):
    """Allow only the current Owner to replace an existing project cover."""
    connection = get_db()
    with connection.cursor() as cursor:
        project = owner_project(cursor, project_id)
    if project is None:
        abort(403)
    if not project["cover_image_path"]:
        return render_project_overview(
            project_id,
            cover_image_errors=(
                "This project does not have a cover image to replace.",
            ),
            status_code=409,
        )

    image_data, extension, errors = _validate_project_cover(
        request.files.get("cover_image")
    )
    if errors:
        # Validate before writing anything so the current cover remains intact.
        return render_project_overview(
            project_id,
            cover_image_errors=errors,
            status_code=400,
        )

    new_filename = f"{uuid4().hex}{extension}"
    try:
        _project_cover_upload_directory().mkdir(parents=True, exist_ok=True)
        (_project_cover_upload_directory() / new_filename).write_bytes(image_data)
    except OSError:
        _remove_project_cover_file(new_filename)
        return render_project_overview(
            project_id,
            cover_image_errors=(
                "The replacement cover image could not be saved. Try again.",
            ),
            status_code=500,
        )

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE projects
                SET cover_image_path = %s
                WHERE project_id = %s
                """,
                (new_filename, project_id),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        _remove_project_cover_file(new_filename)
        raise

    # Delete the old file only after the database safely references the new one.
    _remove_project_cover_file(project["cover_image_path"])
    flash("Project cover image replaced successfully.", "success")
    return redirect(url_for("projects.view_project", project_id=project_id))


@bp.post("/<int:project_id>/cover-image/remove")
@login_required
def remove_project_cover_image(project_id):
    """Allow only the current Owner to confirm and remove a project cover."""
    connection = get_db()
    with connection.cursor() as cursor:
        project = owner_project(cursor, project_id)
    if project is None:
        abort(403)
    if not project["cover_image_path"]:
        return render_project_overview(
            project_id,
            cover_image_errors=("This project does not have a cover image.",),
            status_code=409,
        )
    if request.form.get("confirm_remove") != "yes":
        return render_project_overview(
            project_id,
            cover_image_errors=(
                "Confirm that you want to permanently remove the cover image.",
            ),
            status_code=400,
        )

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE projects
                SET cover_image_path = NULL
                WHERE project_id = %s
                """,
                (project_id,),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise

    _remove_project_cover_file(project["cover_image_path"])
    flash("Project cover image removed successfully.", "success")
    return redirect(url_for("projects.view_project", project_id=project_id))


def available_users(cursor, project_id):
    """Load only registered users who do not already belong to this project."""
    cursor.execute(
        """
        SELECT u.user_id, u.username
        FROM users AS u
        WHERE NOT EXISTS (
            SELECT 1
            FROM project_members AS pm
            WHERE pm.project_id = %s AND pm.user_id = u.user_id
        )
        ORDER BY LOWER(u.username), u.user_id
        """,
        (project_id,),
    )
    return [{"user_id": row[0], "username": row[1]} for row in cursor.fetchall()]


def ownership_transfer_candidates(cursor, project_id, owner_user_id):
    """Return every other registered user, including existing project members."""
    cursor.execute(
        """
        SELECT u.user_id, u.username, u.email, pm.role
        FROM users AS u
        LEFT JOIN project_members AS pm
            ON pm.project_id = %s AND pm.user_id = u.user_id
        WHERE u.user_id <> %s
        ORDER BY
            CASE pm.role
                WHEN 'collaborator' THEN 1
                WHEN 'viewer' THEN 2
                ELSE 3
            END,
            LOWER(u.username),
            u.user_id
        """,
        (project_id, owner_user_id),
    )
    return [
        {
            "user_id": row[0],
            "username": row[1],
            "email": row[2],
            "role": str(row[3]).lower() if row[3] is not None else None,
        }
        for row in cursor.fetchall()
    ]


@bp.get("/<int:project_id>/members")
@login_required
def project_members(project_id):
    """Show live membership controls appropriate to the current user's role."""
    connection = get_db()
    with connection.cursor() as cursor:
        project = accessible_project(cursor, project_id)
        if project is None:
            abort(403)
        members = current_members(cursor, project_id)

    current_role = project["current_user_role"]

    return render_template(
        "projects/project_members.html",
        project=project,
        members=members,
        current_user_id=session["user_id"],
        current_role=current_role,
        can_manage_members=current_role == OWNER_ROLE,
        can_leave_project=current_role in LEAVABLE_ROLES,
    )


@bp.route("/<int:project_id>/transfer-ownership", methods=("GET", "POST"))
@login_required
def transfer_project_ownership(project_id):
    """Show the transfer form and atomically move the sole Owner role."""
    actor_id = session["user_id"]
    connection = get_db()

    if request.method == "GET":
        with connection.cursor() as cursor:
            project = owner_project(cursor, project_id)
            if project is None:
                abort(403)
            candidates = ownership_transfer_candidates(cursor, project_id, actor_id)
        return render_template(
            "projects/transfer_ownership.html",
            project=project,
            candidates=candidates,
        )

    raw_target_user_id = request.form.get("user_id", "")

    try:
        with connection.cursor() as cursor:
            # Authorize and lock the actor before validating the requested
            # target. A non-Owner direct request is always denied with 403.
            cursor.execute(
                """
                SELECT p.name, pm.role
                FROM projects AS p
                INNER JOIN project_members AS pm
                    ON pm.project_id = p.project_id
                WHERE p.project_id = %s AND pm.user_id = %s
                FOR UPDATE OF pm
                """,
                (project_id, actor_id),
            )
            actor_membership = cursor.fetchone()
            if actor_membership is None or str(actor_membership[1]).lower() != OWNER_ROLE:
                abort(403)

            try:
                target_user_id = int(raw_target_user_id)
            except (TypeError, ValueError):
                abort(400, description="Select a valid registered user.")

            if target_user_id == actor_id:
                abort(400, description="You cannot transfer ownership to yourself.")

            cursor.execute(
                """
                SELECT user_id, username
                FROM users
                WHERE user_id = %s
                FOR UPDATE
                """,
                (target_user_id,),
            )
            target_user = cursor.fetchone()
            if target_user is None:
                abort(400, description="The selected user does not exist.")

            # The partial unique index allows only one Owner. Demote the
            # current Owner first; the exact-one-owner constraint is deferred
            # until COMMIT, so the transaction remains safe and atomic.
            cursor.execute(
                """
                UPDATE project_members
                SET role = 'collaborator'
                WHERE project_id = %s
                  AND user_id = %s
                  AND role = 'owner'
                """,
                (project_id, actor_id),
            )

            # Existing Collaborator/Viewer membership is upgraded in place,
            # preserving joined_at and preventing duplicate memberships.
            cursor.execute(
                """
                UPDATE project_members
                SET role = 'owner'
                WHERE project_id = %s AND user_id = %s
                RETURNING user_id
                """,
                (project_id, target_user_id),
            )
            existing_membership = cursor.fetchone()

            if existing_membership is None:
                cursor.execute(
                    """
                    INSERT INTO project_members (project_id, user_id, role)
                    VALUES (%s, %s, 'owner')
                    """,
                    (project_id, target_user_id),
                )

        award_achievements(
            connection,
            target_user_id,
            "owned_projects",
            project_id=project_id,
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise

    flash(
        f"Ownership transferred to {target_user[1]}. You are now a Collaborator.",
        "success",
    )
    return redirect(url_for("projects.project_members", project_id=project_id))


@bp.route("/<int:project_id>/members/add", methods=("GET", "POST"))
@login_required
def add_project_member(project_id):
    """Allow a project owner to add a collaborator or viewer."""
    connection = get_db()
    form = {
        "user_id": request.form.get("user_id", ""),
        "role": request.form.get("role", "").strip().lower(),
        "share_subprojects": request.form.get("share_subprojects") == "1",
    }
    errors = []
    status_code = 200

    with connection.cursor() as cursor:
        project = owner_project(cursor, project_id)
        if project is None:
            abort(403)

        if request.method == "POST":
            try:
                target_user_id = int(form["user_id"])
            except (TypeError, ValueError):
                target_user_id = None
                errors.append("Select a registered user.")

            if form["role"] not in {"collaborator", "viewer"}:
                errors.append("Select either the Collaborator or Viewer role.")

            if target_user_id == session["user_id"]:
                errors.append("You are already the Owner and cannot add yourself again.")

            if errors:
                status_code = 400
            else:
                cursor.execute(
                    """
                    SELECT u.user_id, u.username
                    FROM users AS u
                    WHERE u.user_id = %s
                    """,
                    (target_user_id,),
                )
                target_user = cursor.fetchone()
                if target_user is None:
                    errors.append("The selected user could not be found.")
                    status_code = 404
                else:
                    # An explicit owner invitation reverses a previous leave or
                    # removal before either the effective membership or its
                    # direct grant is recreated.
                    cursor.execute(
                        """
                        DELETE FROM project_member_opt_outs
                        WHERE project_id = %s AND user_id = %s
                        """,
                        (project_id, target_user_id),
                    )
                    try:
                        # PostgreSQL checks the owner's subscription at this
                        # exact write, so stale pages and concurrent requests
                        # cannot bypass the Free five-other-member limit.
                        cursor.execute(
                            """
                            INSERT INTO project_members (project_id, user_id, role)
                            VALUES (%s, %s, %s)
                            ON CONFLICT (project_id, user_id) DO NOTHING
                            RETURNING project_id
                            """,
                            (project_id, target_user_id, form["role"]),
                        )
                    except psycopg2.Error as error:
                        connection.rollback()
                        errors.append(member_limit_error_message(error))
                        status_code = 409
                    else:
                        if cursor.fetchone() is None:
                            errors.append(
                                f"{target_user[1]} already has access to this project."
                            )
                            status_code = 409
                        else:
                            cursor.execute(
                                """
                                INSERT INTO project_member_grants
                                    (source_project_id, project_id, user_id, role,
                                     share_subprojects)
                                VALUES (%s, %s, %s, %s, %s)
                                ON CONFLICT (source_project_id, project_id, user_id)
                                DO UPDATE SET role = EXCLUDED.role,
                                              share_subprojects = EXCLUDED.share_subprojects
                                """,
                                (
                                    project_id,
                                    project_id,
                                    target_user_id,
                                    form["role"],
                                    form["share_subprojects"],
                                ),
                            )
                            connection.commit()
                            scope = (
                                " and shared with all sub-projects"
                                if form["share_subprojects"] else ""
                            )
                            flash(
                                f"{target_user[1]} was added as "
                                f"{form['role'].title()}{scope}.",
                                "success",
                            )
                            return redirect(
                                url_for("projects.project_members", project_id=project_id)
                            )

        users_to_add = available_users(cursor, project_id)

    return (
        render_template(
            "projects/add_project_member.html",
            project=project,
            available_users=users_to_add,
            form=form,
            errors=errors,
        ),
        status_code,
    )


def validate_project_form(form):
    """Validate project fields and return cleaned values and errors."""
    # Treat repeated, leading and trailing whitespace as a single space so
    # visually identical project names are validated consistently.
    name = " ".join(form.get("name", "").split())
    description = form.get("description", "").strip()
    errors = []

    # A project name is required and cannot contain only whitespace.
    if not name:
        errors.append("Enter a project name.")
    elif len(name) > 150:
        errors.append("Project name must be 150 characters or fewer.")

    return {
        "name": name,
        "description": description,
    }, errors


@bp.route("/create", methods=("GET", "POST"))
def create():
    """Display the form and create a project for the logged-in user."""
    user_id = session.get("user_id")

    # SCRUM-41 is available only to logged-in users.
    if user_id is None:
        flash("Log in to create a project.", "error")
        return redirect("/login")

    connection = get_db()
    if request.method == "GET":
        with connection.cursor() as cursor:
            can_nest, parent_projects = hierarchy_form_options(cursor, user_id)
        requested_parent = request.args.get("parent_project_id", "").strip()
        selected_parent = (
            int(requested_parent)
            if requested_parent.isdigit()
            and any(p["project_id"] == int(requested_parent) for p in parent_projects)
            and can_nest
            else None
        )
        return render_template(
            "projects/create.html",
            form={"parent_project_id": selected_parent},
            errors=[],
            can_nest=can_nest,
            parent_projects=parent_projects,
        )

    form, errors = validate_project_form(request.form)
    form["parent_project_id"] = parse_parent_project_id(request.form, errors)

    # The same owner cannot have two projects with the same name.
    if not errors:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT 1
                FROM projects AS p
                JOIN project_members AS pm
                    ON pm.project_id = p.project_id
                WHERE pm.user_id = %s
                  AND pm.role = 'owner'
                  AND LOWER(
                        regexp_replace(
                            BTRIM(p.name),
                            '[[:space:]]+',
                            ' ',
                            'g'
                        )
                    ) = LOWER(%s)
                LIMIT 1
                """,
                (user_id, form["name"]),
            )
            if cursor.fetchone() is not None:
                errors.append("You already own a project with this name.")

    can_nest, parent_projects = False, []
    if "parent_project_id" in request.form and not errors:
        with connection.cursor() as cursor:
            can_nest, parent_projects = hierarchy_form_options(cursor, user_id)
            validate_parent_choice(
                cursor, user_id, form["parent_project_id"], can_nest, errors
            )

    if errors:
        return (
            render_template(
                "projects/create.html",
                form=form,
                errors=errors,
                can_nest=can_nest,
                parent_projects=parent_projects,
            ),
            400,
        )

    try:
        with connection.cursor() as cursor:
            # Create the project and retrieve its generated ID.
            cursor.execute(
                """
                INSERT INTO projects (name, description)
                VALUES (%s, %s)
                RETURNING project_id
                """,
                (form["name"], form["description"] or None),
            )
            project_id = cursor.fetchone()[0]

            # The user who creates the project automatically becomes its owner.
            cursor.execute(
                """
                INSERT INTO project_members (project_id, user_id, role)
                VALUES (%s, %s, 'owner')
                """,
                (project_id, user_id),
            )
            if form["parent_project_id"] is not None:
                cursor.execute(
                    "UPDATE projects SET parent_project_id = %s WHERE project_id = %s",
                    (form["parent_project_id"], project_id),
                )

        newly_unlocked = award_achievements(
            connection,
            user_id,
            "owned_projects",
            project_id=project_id,
        )

        # Save both inserts together as one database transaction.
        connection.commit()
    except Exception as exc:
        connection.rollback()
        if "Free accounts may own at most five active projects" in str(exc):
            return (
                render_template(
                    "projects/create.html",
                    form=form,
                    errors=[
                        "You have reached the Free plan limit of five active projects. "
                        "Archive or delete a project before creating another one, or use a Trial/Premium plan."
                    ],
                    can_nest=can_nest,
                    parent_projects=parent_projects,
                ),
                409,
            )
        hierarchy_error = hierarchy_error_message(exc)
        if hierarchy_error:
            return (
                render_template(
                    "projects/create.html", form=form, errors=[hierarchy_error],
                    can_nest=can_nest, parent_projects=parent_projects,
                ),
                400,
            )
        raise

    flash("Project created successfully.", "success")
    queue_achievement_notifications(newly_unlocked)

    # The shared project-list story will provide this page.
    return redirect("/projects")


@bp.post("/<int:project_id>/archive")
@login_required
def archive_project(project_id):
    """CMP2-9: Allow only the owner to archive an active project."""
    connection = get_db()
    with connection.cursor() as cursor:
        project = owner_project(cursor, project_id)
        if project is None:
            abort(403)
        if project.get("is_archived"):
            flash("This project is already archived.", "info")
            return redirect(url_for("projects.view_project", project_id=project_id))
        cursor.execute(
            """UPDATE projects
               SET archived_at = CURRENT_TIMESTAMP, archived_by_user_id = %s
               WHERE project_id = %s AND archived_at IS NULL""",
            (session["user_id"], project_id),
        )
    connection.commit()
    flash("Project archived. Its history and members have been kept.", "success")
    return redirect(url_for("projects.view_project", project_id=project_id))


@bp.post("/<int:project_id>/restore")
@login_required
def restore_project(project_id):
    """CMP2-9/10: Restore an archived project when the owner limit allows it."""
    connection = get_db()
    with connection.cursor() as cursor:
        project = owner_project(cursor, project_id)
        if project is None:
            abort(403)
        if not project.get("is_archived"):
            flash("This project is already active.", "info")
            return redirect(url_for("projects.view_project", project_id=project_id))
        try:
            cursor.execute(
                """UPDATE projects
                   SET archived_at = NULL, archived_by_user_id = NULL
                   WHERE project_id = %s AND archived_at IS NOT NULL""",
                (project_id,),
            )
            connection.commit()
        except Exception as exc:
            connection.rollback()
            if "Archive another project before restoring this one" in str(exc):
                flash(
                    "This project cannot be restored because your Free plan already has five active projects. "
                    "Archive or delete another active project first, or use a Trial/Premium plan.",
                    "danger",
                )
                return redirect(url_for("projects.view_project", project_id=project_id))
            raise
    flash("Project restored successfully.", "success")
    return redirect(url_for("projects.view_project", project_id=project_id))


@bp.route("/<int:project_id>/edit", methods=("GET", "POST"))
@login_required
def edit_project(project_id):
    """Allow only the current project Owner to edit its name and description."""
    connection = get_db()

    with connection.cursor() as cursor:
        project = owner_project(cursor, project_id)

        # Collaborators, Viewers and non-members cannot edit project details.
        if project is None:
            abort(403)

        if request.method == "GET":
            can_nest, parent_projects = hierarchy_form_options(
                cursor, session["user_id"], project_id
            )
            # Pre-fill the form with the project's existing details.
            form = {
                "name": project["name"],
                "description": project["description"] or "",
                "parent_project_id": project.get("parent_project_id"),
            }
            return render_template(
                "projects/edit.html",
                project=project,
                form=form,
                errors=[],
                can_nest=can_nest,
                parent_projects=parent_projects,
            )

        form, errors = validate_project_form(request.form)
        parent_was_submitted = "parent_project_id" in request.form
        form["parent_project_id"] = (
            parse_parent_project_id(request.form, errors)
            if parent_was_submitted else project.get("parent_project_id")
        )
        can_nest, parent_projects = False, []
        if parent_was_submitted:
            can_nest, parent_projects = hierarchy_form_options(
                cursor, session["user_id"], project_id
            )
            parent_changed = form["parent_project_id"] != project.get(
                "parent_project_id"
            )
            if parent_changed:
                validate_parent_choice(
                    cursor,
                    session["user_id"],
                    form["parent_project_id"],
                    can_nest,
                    errors,
                )

        # The Owner may keep this project's current name, but cannot use the
        # name of another project they own.
        if not errors:
            cursor.execute(
                """
                SELECT 1
                FROM projects AS p
                INNER JOIN project_members AS pm
                    ON pm.project_id = p.project_id
                WHERE pm.user_id = %s
                  AND pm.role = 'owner'
                  AND LOWER(
                        regexp_replace(
                            BTRIM(p.name),
                            '[[:space:]]+',
                            ' ',
                            'g'
                        )
                    ) = LOWER(%s)
                  AND p.project_id <> %s
                LIMIT 1
                """,
                (session["user_id"], form["name"], project_id),
            )
            if cursor.fetchone() is not None:
                errors.append("You already own another project with this name.")

        # Failed validation must leave all existing project details unchanged.
        if errors:
            return (
                render_template(
                    "projects/edit.html",
                    project=project,
                    form=form,
                    errors=errors,
                    can_nest=can_nest,
                    parent_projects=parent_projects,
                ),
                400,
            )

        try:
            if parent_was_submitted:
                cursor.execute(
                    """UPDATE projects
                       SET name = %s, description = %s, parent_project_id = %s
                       WHERE project_id = %s""",
                    (form["name"], form["description"] or None,
                     form["parent_project_id"], project_id),
                )
            else:
                cursor.execute(
                    """UPDATE projects SET name = %s, description = %s
                       WHERE project_id = %s""",
                    (form["name"], form["description"] or None, project_id),
                )
            connection.commit()
        except Exception as exc:
            connection.rollback()
            hierarchy_error = hierarchy_error_message(exc)
            if hierarchy_error:
                return (
                    render_template(
                        "projects/edit.html", project=project, form=form,
                        errors=[hierarchy_error], can_nest=can_nest,
                        parent_projects=parent_projects,
                    ),
                    400,
                )
            raise

    flash("Project details updated successfully.", "success")
    return redirect(url_for("projects.view_project", project_id=project_id))

def _user_display_name(user_id, username, first_name=None, last_name=None):
    """Return the best available display name for a project member."""
    full_name = " ".join(
        part.strip() for part in (first_name, last_name) if part and part.strip()
    )
    return full_name or username or f"User {user_id}"


def _split_entry_by_day(entry):
    """Split one time entry into same-day timeline segments."""
    segments = []
    current_start = entry["start_timestamp"]
    final_end = entry["end_timestamp"]

    while current_start < final_end:
        next_midnight = (current_start + timedelta(days=1)).replace(
            hour=0,
            minute=0,
            second=0,
            microsecond=0,
        )
        segment_end = min(final_end, next_midnight)
        duration_hours = (segment_end - current_start).total_seconds() / 3600

        segment = dict(entry)
        segment.update(
            {
                "start_timestamp": current_start,
                "end_timestamp": segment_end,
                "start_iso": current_start.isoformat(),
                "end_iso": segment_end.isoformat(),
                "start_str": _display_timestamp(current_start),
                "end_str": _display_timestamp(segment_end),
                "duration_hours": round(duration_hours, 2),
                "date_label": current_start.strftime("%d %b %Y"),
            }
        )
        segments.append(segment)
        current_start = segment_end

    return segments


@bp.route("/<int:project_id>/timeline")
@login_required
def shared_timeline(project_id):
    connection = get_db()

    with connection.cursor() as cursor:
        project = accessible_project(cursor, project_id)
        if project is None:
            abort(403)

        cursor.execute(
            """
            SELECT u.user_id, u.username, u.first_name, u.last_name, pm.role
            FROM project_members pm
            JOIN users u ON pm.user_id = u.user_id
            WHERE pm.project_id = %s
            ORDER BY
                CASE pm.role
                    WHEN 'owner' THEN 1
                    WHEN 'collaborator' THEN 2
                    ELSE 3
                END,
                LOWER(COALESCE(NULLIF(u.first_name, ''), u.username)),
                LOWER(COALESCE(NULLIF(u.last_name, ''), u.username)),
                u.user_id
            """,
            (project_id,),
        )
        members_data = [
            {
                "user_id": row[0],
                "username": row[1],
                "display_name": _user_display_name(row[0], row[1], row[2], row[3]),
                "role": str(row[4]).lower(),
                "role_label": str(row[4]).title(),
                "total_hours": 0.0,
            }
            for row in cursor.fetchall()
        ]

        cursor.execute(
            """
            SELECT
                te.time_entry_id,
                te.user_id,
                u.username,
                u.first_name,
                u.last_name,
                te.start_timestamp,
                te.end_timestamp,
                te.activity,
                te.description
            FROM time_entries te
            JOIN users u ON te.user_id = u.user_id
            WHERE te.project_id = %s
            ORDER BY te.start_timestamp ASC, te.time_entry_id ASC
            """,
            (project_id,),
        )
        raw_entries = cursor.fetchall()

    members_by_id = {member["user_id"]: member for member in members_data}
    entries = []
    for row in raw_entries:
        member = members_by_id.get(row[1])
        role_label = member["role_label"] if member else "Former Member"
        entry = {
            "time_entry_id": row[0],
            "user_id": row[1],
            "display_name": _user_display_name(row[1], row[2], row[3], row[4]),
            "role_label": role_label,
            "start_timestamp": row[5],
            "end_timestamp": row[6],
            "activity": row[7],
            "description": row[8],
        }
        entries.extend(_split_entry_by_day(entry))

    for entry in entries:
        member = members_by_id.get(entry["user_id"])
        if member is not None:
            member["total_hours"] += entry["duration_hours"]

    for member in members_data:
        member["total_hours"] = round(member["total_hours"], 2)

    return render_template(
        "projects/timeline.html",
        project=project,
        entries=entries,
        members=members_data,
        project_role=project["current_user_role"],
        project_started_at=_display_timestamp(project["created_at"])
        if project.get("created_at")
        else None,
    )
