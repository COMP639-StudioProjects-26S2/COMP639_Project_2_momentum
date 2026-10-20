"""User-scoped metric and estimation-history queries.

All functions accept an open cursor, return rows or dictionaries, and leave
commit/rollback decisions to their caller.
"""

from ..services.metric_analysis import metric_from_row


def _metric_history_rows(cursor, metric_id, user_id, history_range):
    """Load only the signed-in user's valid records for an estimate."""
    query = """
        SELECT value.value, te.start_timestamp, te.end_timestamp
        FROM time_entry_metric_values AS value
        INNER JOIN metric_definitions AS md
            ON md.metric_id = value.metric_id
        INNER JOIN time_entries AS te
            ON te.time_entry_id = value.time_entry_id
        WHERE value.metric_id = %s
          AND md.user_id = %s
          AND te.user_id = %s
          AND value.value > 0
          AND te.end_timestamp > te.start_timestamp
        ORDER BY te.start_timestamp DESC, te.time_entry_id DESC
    """
    if history_range == "latest10":
        query += " LIMIT 10"
    cursor.execute(query, (metric_id, user_id, user_id))
    return cursor.fetchall()


def _metric_for_user(cursor, metric_id, user_id):
    """Fetch one Metric without revealing whether another user owns its id."""
    cursor.execute(
        """
        SELECT md.metric_id, md.name, md.unit, md.description, md.archived_at,
               EXISTS (
                   SELECT 1
                   FROM time_entry_metric_values AS value
                   WHERE value.metric_id = md.metric_id
               ) OR EXISTS (
                   SELECT 1
                   FROM todo_task_metric_targets AS target
                   WHERE target.metric_id = md.metric_id
               ) AS is_used
        FROM metric_definitions AS md
        WHERE md.metric_id = %s AND md.user_id = %s
        """,
        (metric_id, user_id),
    )
    row = cursor.fetchone()
    return metric_from_row(row) if row is not None else None
