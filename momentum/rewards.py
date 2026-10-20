"""Persistent streak coins, separate from achievement points and subscriptions."""

from contextlib import closing

from .streaks import WEEKDAY_STREAK_CTES

STREAK_MILESTONES = ((3, 25), (5, 60), (10, 150))
BORDERS = {
    "blue": {
        "name": "Momentum Blue",
        "price": 25,
        "description": "A crisp blue ring inspired by Momentum's primary colour.",
    },
    "bronze": {
        "name": "Bronze",
        "price": 50,
        "description": "Warm copper tones with a subtle metallic finish.",
    },
    "teal": {
        "name": "Teal Current",
        "price": 75,
        "description": "A double teal ring for steady progress.",
    },
    "silver": {
        "name": "Silver",
        "price": 100,
        "description": "A polished silver ring with cool navy undertones.",
    },
    "sunrise": {
        "name": "Momentum Sunrise",
        "price": 150,
        "description": "Navy, teal and warm orange in one signature frame.",
    },
    "gold": {
        "name": "Gold",
        "price": 200,
        "description": "A rich gold frame to celebrate your consistency.",
    },
    "shining": {
        "name": "Shining",
        "price": 300,
        "description": "A flowing gold and teal shimmer for standout progress.",
    },
}


def lock_wallet(cursor, user_id):
    """Serialize earning, buying and equipping for this account."""
    cursor.execute(
        "INSERT INTO reward_wallets (user_id) VALUES (%s) ON CONFLICT DO NOTHING",
        (user_id,),
    )
    cursor.execute(
        "SELECT balance, equipped_border FROM reward_wallets WHERE user_id = %s FOR UPDATE",
        (user_id,),
    )
    return cursor.fetchone()


def award_streak_coins(connection, user_id):
    """Award every reached milestone once; caller commits with the entry action.

    Milestone dates stay in the ledger after entries are edited/deleted, so
    replaying a request or restoring the same streak cannot pay it twice.
    All qualifying historical runs are considered, including today's entry.
    """
    with closing(connection.cursor()) as cursor:
        lock_wallet(cursor, user_id)
        milestone_values = ", ".join("(%s, %s)" for _ in STREAK_MILESTONES)
        # The summary calendar deliberately gives today a grace period. For
        # rewards we include today and use the same validity/timezone rules.
        cursor.execute(
            f"""WITH {WEEKDAY_STREAK_CTES},
            reward_calendar AS (
                SELECT day::DATE AS local_date, qd.local_date IS NOT NULL AS qualifies
                FROM account a
                CROSS JOIN LATERAL GENERATE_SERIES(
                    (SELECT MIN(local_date) FROM qualifying_dates),
                    a.local_today, INTERVAL '1 day') day
                LEFT JOIN qualifying_dates qd ON qd.local_date = day::DATE
                WHERE EXTRACT(ISODOW FROM day) BETWEEN 1 AND 5
            ), reward_groups AS (
                SELECT *, SUM(CASE WHEN qualifies THEN 0 ELSE 1 END)
                    OVER (ORDER BY local_date) AS run
                FROM reward_calendar
            ), reward_days AS (
                SELECT local_date,
                    MIN(local_date) OVER (PARTITION BY run) AS streak_start,
                    MAX(local_date) OVER (PARTITION BY run) AS streak_end,
                    ROW_NUMBER() OVER (PARTITION BY run ORDER BY local_date) AS length
                FROM reward_groups WHERE qualifies
            ), milestones(days, coins) AS (VALUES {milestone_values}), awarded AS (
                INSERT INTO coin_transactions
                    (user_id, amount, description, streak_start, milestone, milestone_date)
                SELECT %s, m.coins, m.days || '-weekday streak milestone',
                    d.streak_start, m.days, d.local_date
                FROM reward_days d JOIN milestones m ON d.length = m.days
                WHERE subscription_tier_at(%s) IN ('trial', 'premium')
                AND NOT EXISTS (
                    SELECT 1 FROM coin_transactions previous
                    WHERE previous.user_id = %s AND previous.milestone = m.days
                      AND previous.streak_start <= d.streak_end
                      AND previous.milestone_date >= d.streak_start
                )
                ON CONFLICT DO NOTHING RETURNING amount
            )
            UPDATE reward_wallets SET balance = balance +
                COALESCE((SELECT SUM(amount) FROM awarded), 0)
            WHERE user_id = %s""",
            (
                user_id,
                user_id,
                *(value for pair in STREAK_MILESTONES for value in pair),
                user_id,
                user_id,
                user_id,
                user_id,
            ),
        )


def purchase_border(cursor, user_id, border_key):
    """Return an actionable error or atomically buy at the server's price."""
    border = BORDERS.get(border_key)
    if border is None:
        return "Choose a border from the reward shop."
    balance, _ = lock_wallet(cursor, user_id)
    cursor.execute(
        "SELECT 1 FROM owned_profile_borders WHERE user_id = %s AND border_key = %s",
        (user_id, border_key),
    )
    if cursor.fetchone():
        return "You already own this border."
    if balance < border["price"]:
        return "You do not have enough coins for this border yet."
    cursor.execute(
        "INSERT INTO owned_profile_borders (user_id, border_key) VALUES (%s, %s)",
        (user_id, border_key),
    )
    cursor.execute(
        "UPDATE reward_wallets SET balance = balance - %s WHERE user_id = %s",
        (border["price"], user_id),
    )
    cursor.execute(
        """INSERT INTO coin_transactions (user_id, amount, description, border_key)
           VALUES (%s, %s, %s, %s)""",
        (user_id, -border["price"], "Purchased " + border["name"], border_key),
    )
    return None


def equip_border(cursor, user_id, border_key):
    lock_wallet(cursor, user_id)
    if border_key != "default":
        if border_key not in BORDERS:
            return "Choose a border from the reward shop."
        cursor.execute(
            "SELECT 1 FROM owned_profile_borders WHERE user_id = %s AND border_key = %s",
            (user_id, border_key),
        )
        if not cursor.fetchone():
            return "Purchase this border before equipping it."
    cursor.execute(
        "UPDATE reward_wallets SET equipped_border = %s WHERE user_id = %s",
        (None if border_key == "default" else border_key, user_id),
    )
    return None
