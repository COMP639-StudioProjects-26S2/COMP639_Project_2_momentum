"""Profile and earned-achievement reads scoped to an explicit user ID.

Callers supply an open cursor and own the transaction. Missing profiles return
None; achievement queries return a list of presentation dictionaries.
"""

from ..rewards import BORDERS


def profile_from_row(row):
    """Convert one users-table row into template-friendly profile data."""
    if row is None:
        return None
    return {
        "user_id": row[0],
        "username": row[1],
        "email": row[2],
        "first_name": row[3] or "",
        "last_name": row[4] or "",
        "description": row[5] or "",
        "profile_image_path": row[6],
        "timezone": row[7] if len(row) > 7 and row[7] else "Pacific/Auckland",
        "border": row[8] if len(row) > 8 and row[8] in BORDERS else "default",
    }


def fetch_profile(cursor, user_id):
    """Load the profile belonging to the current authenticated user."""
    cursor.execute(
        """
        SELECT
            user_id,
            username,
            email,
            first_name,
            last_name,
            description,
            profile_image_path,
            timezone,
            (SELECT equipped_border FROM reward_wallets rw WHERE rw.user_id = users.user_id)
        FROM users
        WHERE user_id = %s
        """,
        (user_id,),
    )
    return profile_from_row(cursor.fetchone())


def fetch_earned_achievements(cursor, user_id):
    """Load only permanently unlocked achievements owned by this profile."""
    cursor.execute(
        """
        SELECT ad.name, ad.description, ad.icon_path, ua.unlocked_at
        FROM user_achievements AS ua
        INNER JOIN achievement_definitions AS ad
          ON ad.achievement_id = ua.achievement_id
        WHERE ua.user_id = %s
          AND ua.unlocked_at IS NOT NULL
        ORDER BY ua.unlocked_at DESC, ad.achievement_id DESC
        """,
        (user_id,),
    )
    return [
        {
            "name": row[0],
            "description": row[1],
            "icon_path": row[2],
            "unlocked_at": row[3],
        }
        for row in cursor.fetchall()
    ]
