"""Recorded-work reads restricted to an author with current write access.

Callers supply a connection; these queries never commit or roll back. Missing
or inaccessible entries return None, preventing disclosure of other users IDs.
"""


def most_recent_eligible_entry(connection, user_id, current_time):
    """Return the user's latest editable entry that started before now."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT te.time_entry_id, te.project_id,
                   COALESCE(accessible_project_path(p.project_id, te.user_id), p.name),
                   te.start_timestamp, te.end_timestamp,
                   te.activity, te.description
            FROM time_entries AS te
            INNER JOIN projects AS p ON p.project_id = te.project_id
            INNER JOIN project_members AS pm
                ON pm.project_id = te.project_id
               AND pm.user_id = te.user_id
               AND pm.role IN ('owner', 'collaborator')
            WHERE te.user_id = %s
              AND te.start_timestamp < %s
            ORDER BY te.start_timestamp DESC, te.time_entry_id DESC
            LIMIT 1
            """,
            (user_id, current_time),
        )
        return cursor.fetchone()


def editable_entry(connection, entry_id, user_id):
    """Load an entry only when its author still has write access to the project."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT te.time_entry_id, te.project_id,
                   COALESCE(accessible_project_path(p.project_id, te.user_id), p.name),
                   te.start_timestamp, te.end_timestamp,
                   te.activity, te.description
            FROM time_entries AS te
            INNER JOIN projects AS p ON p.project_id = te.project_id
            INNER JOIN project_members AS pm
                ON pm.project_id = te.project_id
               AND pm.user_id = te.user_id
               AND pm.role IN ('owner', 'collaborator')
            WHERE te.time_entry_id = %s AND te.user_id = %s
            """,
            (entry_id, user_id),
        )
        return cursor.fetchone()
