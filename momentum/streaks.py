"""Weekday time-entry streak calculations for CMP2-19."""


# This CTE is shared by the achievement evaluator and the member-facing
# summary.  It deliberately obtains "today" from PostgreSQL in the member's
# configured timezone so the result is independent of the web server clock.
WEEKDAY_STREAK_CTES = """
account AS (
    SELECT u.timezone,
           (CURRENT_TIMESTAMP AT TIME ZONE u.timezone)::DATE AS local_today
    FROM users AS u
    WHERE u.user_id = %s
),
valid_entries AS (
    SELECT (te.start_timestamp AT TIME ZONE a.timezone)::DATE AS local_date
    FROM time_entries AS te
    CROSS JOIN account AS a
    WHERE te.user_id = %s
      AND te.end_timestamp IS NOT NULL
      AND te.end_timestamp > te.start_timestamp
      AND (te.start_timestamp AT TIME ZONE a.timezone)::DATE <= a.local_today
      AND NOT EXISTS (
          SELECT 1
          FROM time_entries AS overlapping
          WHERE overlapping.user_id = te.user_id
            AND overlapping.time_entry_id <> te.time_entry_id
            AND overlapping.end_timestamp IS NOT NULL
            AND overlapping.start_timestamp < te.end_timestamp
            AND overlapping.end_timestamp > te.start_timestamp
      )
),
qualifying_dates AS (
    SELECT DISTINCT ve.local_date
    FROM valid_entries AS ve
    WHERE EXTRACT(ISODOW FROM ve.local_date) BETWEEN 1 AND 5
),
calendar_bounds AS (
    SELECT MIN(qd.local_date) AS first_date,
           CASE EXTRACT(ISODOW FROM a.local_today)::INTEGER
               WHEN 6 THEN a.local_today - 1
               WHEN 7 THEN a.local_today - 2
               ELSE CASE
                   WHEN EXISTS (
                       SELECT 1 FROM qualifying_dates
                       WHERE local_date = a.local_today
                   ) THEN a.local_today
                   ELSE a.local_today - 1
               END
           END AS last_required_date
    FROM account AS a
    LEFT JOIN qualifying_dates AS qd ON TRUE
    GROUP BY a.local_today
),
weekday_calendar AS (
    SELECT day::DATE AS local_date,
           (qd.local_date IS NOT NULL) AS qualifies
    FROM calendar_bounds AS bounds
    CROSS JOIN LATERAL GENERATE_SERIES(
        bounds.first_date,
        bounds.last_required_date,
        INTERVAL '1 day'
    ) AS day
    LEFT JOIN qualifying_dates AS qd ON qd.local_date = day::DATE
    WHERE EXTRACT(ISODOW FROM day) BETWEEN 1 AND 5
),
labelled_weekdays AS (
    SELECT local_date, qualifies,
           SUM(CASE WHEN qualifies THEN 0 ELSE 1 END)
               OVER (ORDER BY local_date) AS streak_group
    FROM weekday_calendar
),
streak_runs AS (
    SELECT streak_group, COUNT(*)::INTEGER AS streak_length,
           MAX(local_date) AS end_date
    FROM labelled_weekdays
    WHERE qualifies
    GROUP BY streak_group
),
streak_summary AS (
    SELECT
        COALESCE(MAX(sr.streak_length) FILTER (
            WHERE sr.end_date = (SELECT MAX(local_date) FROM weekday_calendar)
        ), 0)::INTEGER AS current_streak,
        COALESCE(MAX(sr.streak_length), 0)::INTEGER AS longest_streak
    FROM streak_runs AS sr
)
"""


def fetch_streak_summary(cursor, user_id):
    """Return current/longest weekday streaks for one member."""
    cursor.execute(
        f"WITH {WEEKDAY_STREAK_CTES} "
        "SELECT current_streak, longest_streak FROM streak_summary",
        (user_id, user_id),
    )
    row = cursor.fetchone()
    return {
        "current": int(row[0] if row else 0),
        "longest": int(row[1] if row else 0),
    }
