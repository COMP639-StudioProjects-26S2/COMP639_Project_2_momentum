# Momentum

Momentum is a web application for tracking time and coordinating project work. It combines personal time entries and reports with shared projects, task planning, progress metrics, and subscription-aware features.

## Project goals

The project is intended to provide a usable end-to-end workflow for planning work, recording time, and reviewing progress. The current application includes the following areas:

- **Accounts and profiles:** registration, login, password changes, profile details, and profile image management.
- **Time tracking:** create, edit, delete, and finish time entries; use a calendar and timeline; associate entries with projects; add labels and custom metric values.
- **Projects and collaboration:** create and manage projects, manage membership and roles, share projects, transfer ownership, build nested project hierarchies, and review activity.
- **Project tasks:** create and assign tasks, set estimates and metric targets, track work sessions with pause/resume, and retain historical time records when task actions become restricted after subscription expiry.
- **Reports and exports:** project and personal summaries, activity reports, configurable custom reports, CSV/JSON exports, and printable timesheets.
- **Goals and achievements:** configure tracking goals, view progress and consistency streaks, and earn/view achievements.
- **Subscriptions:** view plans, manage trials and Premium status, review payment history and receipts, and enforce feature limits.
- **AI metric insights:** generate insights for task metrics when an OpenRouter API key is configured.


## Technology

- Python 3
- Flask 3
- PostgreSQL
- psycopg2
- Jinja templates, Bootstrap-based UI, and application CSS/JavaScript
- `unittest` tests; one browser interaction test uses Node.js

## Requirements

- Python 3.10 or later (use the version required by your course environment)
- PostgreSQL
- Git
- Node.js only if running the calendar browser interaction test

## Local setup

1. Clone the repository and enter its directory.
2. Create and activate a virtual environment.
3. Install Python dependencies:

   ```bash
   python -m venv .venv
   # Windows PowerShell
   .venv\Scripts\Activate.ps1
   # macOS/Linux
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

4. Create a separate, empty PostgreSQL database for local development. Do not use a shared tutor or production database.
5. Copy `.env.example` to `.env`, then set a private secret key and your local database connection details. Keep `.env` out of version control.
6. In pgAdmin or `psql`, apply the SQL files in this order:

   ```text
   sql/database_schema.sql
   sql/003_premium_feature.sql
   sql/005_todo_list.sql
   sql/006_metrics.sql
   sql/007_nested_project_hierarchies.sql
   sql/008_share_nested_projects.sql
   sql/009_nested_project_time_reporting.sql
   sql/010_project_membership_revocations.sql
   sql/011_time_entry_labels.sql
   sql/database_seed.sql
   sql/004_gamification.sql
   sql/012_subscription_expiry_reminders.sql
   sql/013_subscription_renewal.sql
   sql/014_streak_rewards.sql
   ```

   `sql/database_seed.sql` removes and recreates Momentum data, so use it only for a disposable local development database. PythonAnywhere uses a separate deployment seed; follow that deployment-specific setup instead. See [docs/DATABASE_SETUP.md](docs/DATABASE_SETUP.md) for local database details.

7. Start the Flask development server:

   ```bash
   python app.py
   ```

8. Open `http://127.0.0.1:5000` in a browser.

## Configuration

The application reads local settings from `.env` through `python-dotenv`.

| Variable | Purpose |
| --- | --- |
| `SECRET_KEY` | Flask session signing key; set a random private value. |
| `DATABASE_HOST` | PostgreSQL host. |
| `DATABASE_PORT` | PostgreSQL port, usually `5432`. |
| `DATABASE_NAME` | Local database name. |
| `DATABASE_USER` | PostgreSQL user. |
| `DATABASE_PASSWORD` | PostgreSQL password. |
| `OPENROUTER_API_KEY` | Optional key for AI metric insights. |
| `OPENROUTER_API_URL` | Optional OpenRouter-compatible chat completions endpoint. |
| `OPENROUTER_MODEL` | Optional model identifier for metric insights. |
| `OPENROUTER_TIMEOUT` | Request timeout in seconds. |
| `APP_PUBLIC_URL` | Optional public application URL for generated links. |

The example environment file lists the database and secret settings. Optional AI settings can be added locally when using that feature.

## Running tests

Run the Python test suite from the repository root:

```bash
python -m unittest discover -s tests -v
```

Run a focused story suite when changing one feature, for example:

```bash
python -m unittest tests.test_cmp2_31_standard_csv -v
python -m unittest tests.test_cmp2_32_task_expiry -v
```

Tests use mocked database connections for many route and permission cases. A passing automated suite does not replace manual checks against a configured PostgreSQL database and browser workflows. The calendar interaction test is `node tests/test_calendar_interactions.cjs`; it uses Node.js built-in modules and needs no browser packages.

For formatting and import checks, install development dependencies and run:

```text
python -m pip install -r requirements-dev.txt
python -m ruff check momentum app.py
python -m ruff format --check momentum app.py
```

The GitHub code-check workflow runs these checks, the Python suite, and the
calendar interaction test. See the architecture guide for module ownership,
transaction rules, and optional database tests.

## Project documentation

- [Architecture and contribution guide](docs/ARCHITECTURE.md)
- [Submission review and GenAI evidence](docs/SUBMISSION_REVIEW.md)
- [Database setup](docs/DATABASE_SETUP.md)
- [UI style guide](docs/UI_STYLE_GUIDE.md)
- [Team workflow](docs/TEAM_WORKFLOW.md)
- [Naming conventions](docs/NAMING_CONVENTIONS.md)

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
