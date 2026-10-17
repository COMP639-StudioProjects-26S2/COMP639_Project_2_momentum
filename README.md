# COMP639_Project_2_momentum

## Streak coins and profile borders (CMP2-62)

For both existing and new databases, apply `sql/014_streak_rewards.sql` after
the base schema and earlier migrations. All database changes for this feature
live in this new migration; previous SQL files remain unchanged. The migration
is safe to run again.

Migration 014 also adds three dedicated development test accounts (all use
password `Momentum123!`): `reward_shop_full` with 1,175 coins,
`reward_shop_basic` with 320 coins, and `reward_streak_test` with 0 coins.
The full account can buy all seven borders (900 coins total); the basic account
can buy the Shining border. Extra funds come from separate historical streaks
and are credited once, including for accounts seeded by the earlier version.
Each receives a Premium trial and has two qualifying weekdays immediately before the migration's execution
date in Pacific/Auckland. On a weekday, log a completed entry dated today in
**Reward testing workspace** to reach three weekdays and earn another 25 coins.
Weekends do not advance streaks; test on the next weekday instead. Rerunning
014 preserves existing test accounts and their progress rather than resetting
them. Use these accounts soon after creation so a missed weekday does not
break the prepared streak.

Open **My profile → Reward shop & profile borders**, or **Reward shop** in the
account menu. Active Trial and Premium members can earn coins and use the shop.
Free and expired accounts are directed to pricing. Existing coins, owned borders,
and the currently equipped border are preserved after expiry.
Rewards follow the existing weekday streak rules: at least one completed,
positive-duration, non-overlapping entry in the account timezone per weekday.
Weekends are skipped; a missing weekday breaks the streak after that day ends.

Starter milestones are 3 weekdays / 25 coins, 5 / 60, and 10 / 150. Border prices
are 25 coins (Momentum Blue), 50 (Bronze), 75 (Teal Current), 100 (Silver),
150 (Momentum Sunrise), 200 (Gold), and 300 (Shining). Shining has a gentle
animated shimmer, disabled when reduced motion is requested. The reward shop
appears directly after Achievement in the profile menu.
These settings live in `momentum/rewards.py`. Borders use the existing design
tokens in `momentum/static/css/app.css`, without external image assets.

Coins are awarded in the same transaction as completed-entry achievement
evaluation. Opening the shop also credits previously reached milestones,
including historical streaks. Each milestone pays once per qualifying streak;
replays and backfilling an already rewarded run cannot repay that milestone.
Purchases are serialized per wallet, use server-side prices, and record a debit
alongside ownership. Equipping requires ownership; default is always available.
Coins never change achievement points, leaderboard rankings, or premium access.

Run the regular tests with `.venv/Scripts/python.exe -m unittest discover -s tests`.
For the isolated PostgreSQL reward tests, set `MOMENTUM_REWARD_DB_TESTS=1` and run
`test_cmp2_62_rewards_database.py` through unittest discovery. These tests use
private schemas and roll back all changes.
