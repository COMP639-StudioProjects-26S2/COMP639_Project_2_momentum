# Local database setup

Use a separate PostgreSQL database per developer, for example
`momentum_samuel` or `momentum_bella`. Do not use the tutor/deployment database
for local development.

## First-time setup

1. In pgAdmin, create an empty database.
2. Copy `.env.example` to `.env` and enter that database's host, port, name,
   user, and password. Keep `.env` private.
3. Select the database in pgAdmin's Query Tool and run these scripts in order:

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

   Migrations `001` and `002` are already represented in the comprehensive
   schema. Gamification runs after the seed because its demonstration awards
   refer to the seeded users and time entries.

`database_seed.sql` deliberately removes and recreates all Momentum data. It
is safe only for a disposable development database.

The schema uses a standard PostgreSQL trigger to prevent overlapping entries.
It does not require database-superuser permissions, so it can also be run on
PythonAnywhere.

## Verification query

```sql
SELECT
    (SELECT COUNT(*) FROM users) AS users,
    (SELECT COUNT(*) FROM projects) AS projects,
    (SELECT COUNT(*) FROM project_members) AS memberships,
    (SELECT COUNT(*) FROM time_entries) AS time_entries;
```

Immediately after the base seed: 50 users, 150 projects, 250 memberships,
and 1,500 time entries. Migration 014 then adds three reward demonstration
accounts and their workspaces/history, so final counts are higher. The 100 individual projects have an owner only; the 50 shared projects
each have an owner, collaborator, and viewer. The seed also provides active
Premium and Trial accounts, an expired Trial, To-do examples, Metric history,
task estimates, nested project paths, and personal time-entry Labels.

## Feature migrations

`001_create_users.sql` remains the focused SCRUM-36 migration. For a fresh
database, prefer the comprehensive `database_schema.sql`; it includes the same
users table plus the shared project and time-entry tables. Coordinate changes to
the comprehensive schema with the database owner before merging them.

Personal time-entry labels require `sql/011_time_entry_labels.sql`. Apply it
after `sql/003_premium_feature.sql`, because its database safeguards use the
subscription-tier function introduced by migration 003.

## Subscription-expiry task (CMP2-7)

After applying `sql/003_premium_feature.sql`, schedule the following command at
least once per day on PythonAnywhere (or run it manually after a deployment):

```text
python3 -m momentum.subscription_expiry
```

The task calls `expire_subscriptions()` inside one database transaction. It is
safe to run more than once: it changes only active trial or Premium records
whose end timestamp has passed, preserves projects and payment history, and
returns the account to Free. Premium-only database checks use
`subscription_tier_at()` as well, so expiry is enforced even before the next
scheduled pass runs.

## Later feature migrations

Existing databases also need `012_subscription_expiry_reminders.sql`,
`013_subscription_renewal.sql`, and `014_streak_rewards.sql`, in that order.
Migration 012 stores reminder dismissal per expiry date; 013 adds the renewal
transaction; 014 adds reward wallets, the ledger, border ownership, and three
development demonstration accounts. Apply 014 after the gamification migration.
These migrations preserve existing application data. Do not rerun the base seed
to upgrade an existing deployment.
