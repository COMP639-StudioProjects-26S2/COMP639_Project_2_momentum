"""Reusable overlap validation for time entries.

SCRUM-50 requires a user's time entries not to overlap, even when the
entries belong to different projects.
"""


def has_overlapping_time_entry(
    connection,
    user_id,
    start_timestamp,
    end_timestamp,
    exclude_entry_id=None,
):
    """Return True when the proposed time period overlaps an existing entry.

    The overlap rule is:

        existing start < proposed end
        AND
        existing end > proposed start

    Strict comparisons allow adjacent entries. For example, an entry ending
    at 10:00 and another starting at 10:00 do not overlap.

    exclude_entry_id is used while editing so that the entry is not compared
    with itself.
    """

    query = """
        SELECT EXISTS (
            SELECT 1
            FROM time_entries
            WHERE user_id = %s
              AND start_timestamp < %s
              AND end_timestamp > %s
    """

    parameters = [
        user_id,
        end_timestamp,
        start_timestamp,
    ]

    # When editing an entry, ignore the record currently being edited.
    if exclude_entry_id is not None:
        query += " AND time_entry_id <> %s"
        parameters.append(exclude_entry_id)

    query += ")"

    with connection.cursor() as cursor:
        cursor.execute(query, tuple(parameters))
        result = cursor.fetchone()

    return result[0]
