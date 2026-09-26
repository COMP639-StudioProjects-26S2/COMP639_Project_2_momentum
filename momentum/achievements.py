"""Automatic achievement progress and award evaluation for CMP2-14."""


SUPPORTED_TRIGGERS = frozenset({"owned_projects", "completed_time_entries"})


def award_achievements(connection, user_id, trigger_type, project_id=None):
    """Update progress and return achievements newly unlocked by this event.

    The caller owns the transaction.  This keeps the qualifying action and its
    award atomic: either both are committed, or neither is.  Existing unlocks
    are never cleared or awarded twice, and inactive definitions are ignored.
    """
    if trigger_type not in SUPPORTED_TRIGGERS:
        raise ValueError(f"Unsupported achievement trigger: {trigger_type}")

    if trigger_type == "owned_projects":
        progress_sql = """
            SELECT COUNT(*)::NUMERIC
            FROM project_members
            WHERE user_id = %s AND role = 'owner'
        """
    else:
        progress_sql = """
            SELECT COUNT(*)::NUMERIC
            FROM time_entries
            WHERE user_id = %s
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
                SELECT progress_count.count AS progress_value
                FROM (
                    {progress_sql}
                ) AS progress_count
            ),
            candidates AS (
                SELECT
                    ad.achievement_id,
                    ad.name,
                    ad.points,
                    cp.progress_value,
                    ad.target_value,
                    (ua.unlocked_at IS NOT NULL) AS was_unlocked
                FROM achievement_definitions AS ad
                CROSS JOIN current_progress AS cp
                LEFT JOIN user_achievements AS ua
                  ON ua.user_id = %s
                 AND ua.achievement_id = ad.achievement_id
                CROSS JOIN eligible_user AS eu
                WHERE eu.tier IN ('trial', 'premium')
                  AND ad.is_active
                  AND ad.trigger_type = %s
            ),
            newly_unlocked AS (
                SELECT achievement_id, name, points
                FROM candidates
                WHERE NOT was_unlocked AND progress_value >= target_value
            ),
            progress_update AS (
                INSERT INTO user_achievements
                    (user_id, achievement_id, project_id,
                     progress_value, unlocked_at)
                SELECT
                    %s,
                    achievement_id,
                    CASE WHEN progress_value >= target_value THEN %s ELSE NULL END,
                    progress_value,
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
                    )
                RETURNING achievement_id
            )
            SELECT nu.achievement_id, nu.name, nu.points
            FROM newly_unlocked AS nu
            INNER JOIN progress_update AS pu
              ON pu.achievement_id = nu.achievement_id
            ORDER BY nu.achievement_id
            """,
            (user_id, user_id, user_id, trigger_type, user_id, project_id),
        )
        return [
            {"achievement_id": row[0], "name": row[1], "points": row[2]}
            for row in cursor.fetchall()
        ]
    finally:
        cursor.close()
