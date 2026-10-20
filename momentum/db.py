"""Small raw-psycopg database helper used by feature routes.

The project intentionally uses parameterised SQL rather than an ORM.
"""

import os
from datetime import date

import psycopg2
from flask import g


def get_db():
    """Return the current request's PostgreSQL connection."""
    if "db" not in g:
        g.db = psycopg2.connect(
            host=os.environ.get("DATABASE_HOST", "localhost"),
            port=os.environ.get("DATABASE_PORT", "5432"),
            dbname=os.environ.get("DATABASE_NAME"),
            user=os.environ.get("DATABASE_USER"),
            password=os.environ.get("DATABASE_PASSWORD"),
        )
    return g.db


def close_db(_error=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def validate_export_request(start_date, end_date):
    """Validate dates before sending an export request to PostgreSQL."""
    try:
        start = (
            start_date
            if isinstance(start_date, date)
            else date.fromisoformat(start_date)
        )
        end = end_date if isinstance(end_date, date) else date.fromisoformat(end_date)
    except (TypeError, ValueError):
        return "Select a valid start and end date."

    if end < start:
        return "End date cannot be earlier than the start date."

    return None


def assert_export_allowed(connection, user_id, project_ids, start_date, end_date):
    """Run the database-backed export guard using the current connection.

    The guard evaluates membership and subscription tier when the request is
    processed, so a stale page or crafted POST cannot bypass the Free limit.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT assert_export_allowed(%s, %s, %s, %s)",
            (user_id, project_ids, start_date, end_date),
        )


def export_error_message(error):
    """Return only the intentional SQL-guard messages to an end user."""
    message = getattr(getattr(error, "diag", None), "message_primary", None)
    if message in {
        "Select a valid export date range",
        "Select at least one project to export",
        "Export includes a project the user cannot export",
        "Free accounts may export one project and at most 31 days",
    }:
        return message
    return "Unable to validate this export. Please try again."


def get_exportable_projects(user_id):
    """
    AC 1 & AC 5: Fetches projects where the user is an 'owner' or 'collaborator'.
    Viewers are strictly excluded from this query.
    """
    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT p.project_id,
                   COALESCE(accessible_project_path(p.project_id, pm.user_id), p.name)
            FROM projects p
            JOIN project_members pm ON p.project_id = pm.project_id
            WHERE pm.user_id = %s AND pm.role IN ('owner', 'collaborator')
            ORDER BY p.name ASC
        """,
            (user_id,),
        )
        return cursor.fetchall()


def verify_user_projects(user_id, project_ids):
    """
    AC 7 (Security): Checks the database to ensure the user is an owner/collaborator
    for ALL the project IDs submitted in the form.
    """
    if not project_ids:
        return False
    connection = get_db()
    with connection.cursor() as cursor:
        # We count how many of the submitted project_ids the user actually has access to
        cursor.execute(
            """
            SELECT COUNT(project_id) FROM project_members
            WHERE user_id = %s 
              AND role IN ('owner', 'collaborator')
              AND project_id = ANY(%s)
        """,
            (user_id, project_ids),
        )

        # If the count matches the length of the submitted list, it's safe!
        valid_count = cursor.fetchone()[0]
        return valid_count == len(set(project_ids))


def get_csv_export_data(user_id, start_date, end_date, project_ids):
    """
    Fetches time entries for the selected projects and dates.
    Calculates duration and JOINs project_members to get the user's specific role.
    """
    connection = get_db()
    assert_export_allowed(connection, user_id, project_ids, start_date, end_date)
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT 
                to_char(te.start_timestamp, 'YYYY-MM-DD HH24:MI:SS') as start_time,
                to_char(te.end_timestamp, 'YYYY-MM-DD HH24:MI:SS') as end_time,
                COALESCE(accessible_project_path(p.project_id, te.user_id), p.name) as project_name,
                te.activity,
                te.description,
                ROUND((EXTRACT(EPOCH FROM (te.end_timestamp - te.start_timestamp)) / 3600.0)::numeric, 2) as duration,
                INITCAP(pm.role::text) as project_role  -- NEW: Grabs role and capitalizes it (e.g., 'Owner')
            FROM time_entries te
            JOIN projects p ON te.project_id = p.project_id
            JOIN project_members pm ON te.project_id = pm.project_id AND te.user_id = pm.user_id
            WHERE te.user_id = %s
              AND te.start_timestamp >= %s
              AND te.start_timestamp < (%s::date + interval '1 day')
              AND te.project_id = ANY(%s)
            ORDER BY te.start_timestamp ASC
        """,
            (user_id, start_date, end_date, project_ids),
        )
        return cursor.fetchall()
