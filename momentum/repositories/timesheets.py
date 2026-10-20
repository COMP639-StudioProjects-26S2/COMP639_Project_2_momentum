"""Project and completed-work queries for printable timesheets.

The caller supplies a cursor and owns subscription checks and transactions.
"""

from datetime import datetime, time, timedelta

from ..timezones import DEFAULT_TIMEZONE as LOCAL_TIME_ZONE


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
