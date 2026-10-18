"""Automatic achievement progress and award evaluation for CMP2-14."""

from flask import flash, has_request_context, session

from .streaks import WEEKDAY_STREAK_CTES
from .rewards import award_streak_coins


ACHIEVEMENT_METRICS = {
    "owned_projects": "Projects owned",
    "completed_time_entries": "Completed time entries",
    "meaningful_descriptions": "Entries with a description of 20+ characters",
    "tracked_minutes": "Total tracked minutes",
    "distinct_projects_tracked": "Distinct projects with tracked time",
    "distinct_tracking_days": "Distinct days with tracked time",
    "weekly_distinct_tracking_days": "Most tracked days in one Monday–Sunday week",
    "daily_goal_completions": "Completed daily tracking goals",
    "weekly_goal_completions": "Completed weekly tracking goals",
    "weekday_streak": "Consecutive qualifying weekdays",
}

# These are event families, not the definition metrics shown in the admin UI.
# A time-entry event recalculates all time-entry metrics in one query.
SUPPORTED_TRIGGERS = frozenset({"owned_projects", "completed_time_entries"})


def award_achievements(connection, user_id, trigger_type, project_id=None):
    """Update progress and return achievements newly unlocked by this event.

    The caller owns the transaction.  This keeps the qualifying action and its
    award atomic: either both are committed, or neither is.  Existing unlocks
    are never cleared or awarded twice, and inactive definitions are ignored.
    """
    if trigger_type not in SUPPORTED_TRIGGERS:
        raise ValueError(f"Unsupported achievement trigger: {trigger_type}")

    if trigger_type == "completed_time_entries":
        award_streak_coins(connection, user_id)

    if trigger_type == "owned_projects":
        progress_sql = """
            SELECT 'owned_projects'::VARCHAR AS trigger_type,
                   COUNT(*)::NUMERIC AS progress_value
            FROM project_members
            WHERE user_id = %s AND role = 'owner'
        """
    else:
        # One entry event can advance several starter achievements.  Build the
        # user's local date once, then expose one progress row per measurable
        # rule so definitions remain data driven.
        progress_sql = f"""
            WITH {WEEKDAY_STREAK_CTES},
            user_entries AS (
                SELECT
                    te.project_id,
                    te.start_timestamp,
                    te.end_timestamp,
                    te.description,
                    (te.start_timestamp AT TIME ZONE u.timezone)::DATE AS local_date
                FROM time_entries AS te
                INNER JOIN users AS u ON u.user_id = te.user_id
                WHERE te.user_id = %s
                  AND te.end_timestamp IS NOT NULL
                  AND te.end_timestamp > te.start_timestamp
            ),
            weekly_days AS (
                SELECT
                    DATE_TRUNC('week', local_date::TIMESTAMP) AS local_week,
                    COUNT(DISTINCT local_date)::NUMERIC AS active_days
                FROM user_entries
                GROUP BY DATE_TRUNC('week', local_date::TIMESTAMP)
            )
            SELECT 'completed_time_entries'::VARCHAR AS trigger_type,
                   COUNT(*)::NUMERIC AS progress_value
            FROM user_entries
            UNION ALL
            SELECT 'meaningful_descriptions'::VARCHAR, COUNT(*)::NUMERIC
            FROM user_entries
            WHERE CHAR_LENGTH(BTRIM(COALESCE(description, ''))) >= 20
            UNION ALL
            SELECT 'tracked_minutes'::VARCHAR,
                   COALESCE(SUM(EXTRACT(EPOCH FROM
                       (end_timestamp - start_timestamp)) / 60), 0)::NUMERIC
            FROM user_entries
            UNION ALL
            SELECT 'distinct_projects_tracked'::VARCHAR,
                   COUNT(DISTINCT project_id)::NUMERIC
            FROM user_entries
            UNION ALL
            SELECT 'distinct_tracking_days'::VARCHAR,
                   COUNT(DISTINCT local_date)::NUMERIC
            FROM user_entries
            UNION ALL
            SELECT 'weekly_distinct_tracking_days'::VARCHAR,
                   COALESCE(MAX(active_days), 0)::NUMERIC
            FROM weekly_days
            UNION ALL
            SELECT 'weekday_streak'::VARCHAR, current_streak::NUMERIC
            FROM streak_summary
        """

    # Use a cursor owned by this helper so callers can evaluate from any route
    # without coupling the evaluator to a route's existing cursor lifetime.
    cursor = connection.cursor()
    try:
        cursor.execute(
            f"""
            WITH eligible_user AS (
                SELECT subscription_tier_at(%s) AS tier
            ),
            current_progress AS (
                {progress_sql}
            ),
            candidates AS (
                SELECT
                    ad.achievement_id,
                    ad.name,
                    ad.description,
                    ad.points,
                    ad.icon_path,
                    cp.progress_value,
                    ad.target_value,
                    (ua.unlocked_at IS NOT NULL) AS was_unlocked
                FROM achievement_definitions AS ad
                INNER JOIN current_progress AS cp
                  ON cp.trigger_type = ad.trigger_type
                LEFT JOIN user_achievements AS ua
                  ON ua.user_id = %s
                 AND ua.achievement_id = ad.achievement_id
                CROSS JOIN eligible_user AS eu
                WHERE eu.tier IN ('trial', 'premium')
                  AND ad.is_active
            ),
            newly_unlocked AS (
                SELECT achievement_id, name, description, points, icon_path
                FROM candidates
                WHERE NOT was_unlocked AND progress_value >= target_value
            ),
            progress_update AS (
                INSERT INTO user_achievements
                    (user_id, achievement_id, project_id,
                     progress_value, unlocked_at, notification_seen_at)
                SELECT
                    %s,
                    achievement_id,
                    CASE WHEN progress_value >= target_value THEN %s ELSE NULL END,
                    progress_value,
                    CASE WHEN progress_value >= target_value
                         THEN CURRENT_TIMESTAMP ELSE NULL END,
                    CASE WHEN progress_value >= target_value
                         THEN CURRENT_TIMESTAMP ELSE NULL END
                FROM candidates
                ON CONFLICT (user_id, achievement_id) DO UPDATE
                SET progress_value = EXCLUDED.progress_value,
                    project_id = CASE
                        WHEN user_achievements.unlocked_at IS NULL
                             AND EXCLUDED.unlocked_at IS NOT NULL
                        THEN EXCLUDED.project_id
                        ELSE user_achievements.project_id
                    END,
                    unlocked_at = COALESCE(
                        user_achievements.unlocked_at,
                        EXCLUDED.unlocked_at
                    ),
                    notification_seen_at = CASE
                        WHEN user_achievements.unlocked_at IS NULL
                             AND EXCLUDED.unlocked_at IS NOT NULL
                        THEN EXCLUDED.notification_seen_at
                        ELSE user_achievements.notification_seen_at
                    END
                RETURNING achievement_id
            )
            SELECT nu.achievement_id, nu.name, nu.description,
                   nu.points, nu.icon_path
            FROM newly_unlocked AS nu
            INNER JOIN progress_update AS pu
              ON pu.achievement_id = nu.achievement_id
            ORDER BY nu.achievement_id
            """,
            (
                (user_id, user_id, user_id, user_id, user_id, user_id, project_id)
                if trigger_type == "completed_time_entries"
                else (user_id, user_id, user_id, user_id, project_id)
            ),
        )
        unlocked = [
            {
                "achievement_id": row[0],
                "name": row[1],
                "reason": row[2],
                "points": row[3],
                "icon_path": row[4] if len(row) > 4 else None,
            }
            for row in cursor.fetchall()
        ]
        if (
            unlocked
            and has_request_context()
            and session.get("user_id") == user_id
        ):
            latest = unlocked[-1]
            session["recent_achievement"] = {
                "name": latest["name"],
                "icon_path": latest["icon_path"],
            }
        return unlocked
    finally:
        cursor.close()


def queue_achievement_notifications(achievements):
    """Queue one grouped, single-use notification for newly unlocked awards."""
    if not achievements:
        return

    notifications = []
    for achievement in achievements:
        notifications.append(
            {
                "name": achievement["name"],
                "reason": achievement.get("reason")
                or "You reached this achievement's requirement.",
                "icon_path": achievement.get("icon_path")
                or "/static/images/achievements/trophy.svg",
                "points": achievement.get("points", 0),
            }
        )
    flash(notifications, "achievement_unlocks")
