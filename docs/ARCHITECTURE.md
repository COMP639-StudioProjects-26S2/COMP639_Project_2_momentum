# Code structure and contribution guide

Momentum uses Flask, Jinja, JavaScript, and parameterised PostgreSQL queries.
The polish branch keeps the existing features, database schema, public URLs,
Flask endpoint names, and template contracts.

## Where to find things

| Responsibility | Location |
| --- | --- |
| App configuration, shared hooks, error pages | `momentum/__init__.py` |
| Feature blueprint registration | `momentum/routes/__init__.py` |
| Session login decorator | `momentum/auth.py` |
| Project visibility, ownership, and recording access | `momentum/project_access.py` |
| Live paid-feature access and subscription session state | `momentum/subscription_state.py` |
| Current user's timezone and fallback | `momentum/timezones.py` |
| Shared image validation and storage | `momentum/image_uploads.py` |
| HTTP input, responses, redirects, flash messages | `momentum/routes/` |
| Form validation and calculations | `momentum/services/` |
| Extracted database reads and membership writes | `momentum/repositories/` |
| Achievements, rewards, streaks, metric/label persistence | Existing feature modules in `momentum/` |
| Templates and browser assets | `momentum/templates/`, `momentum/static/` |
| Schema, migrations, and demonstration records | `sql/` |
| Feature acceptance and regression tests | `tests/` |

### Feature ownership

| Feature | Routes | Supporting modules |
| --- | --- | --- |
| Accounts | `auth.py`, `profile.py` | `services/account_validation.py`, `services/profile_validation.py`, `repositories/profiles.py` |
| Membership, invitations, ownership transfers, leaving/removal | `project_members.py` | `repositories/project_members.py`, `project_access.py` |
| Project lifecycle, cover images, activity, shared timeline | `projects.py` | `services/projects.py`, `image_uploads.py`, `project_access.py` |
| Time entries and calendar | `time_entries.py` | `services/time_entries.py`, `repositories/time_entries.py`, `time_entry_validation.py` |
| Tasks and work sessions | `project_tasks.py`, `task_work_sessions.py` | `services/tasks.py`, `repositories/tasks.py`, `metrics.py` |
| Metric management and predictions | `routes/metrics.py` | `services/metric_analysis.py`, `repositories/metrics.py`, `ai_insights.py` |
| Custom reports | `reports.py` | `services/reporting.py`, `project_hierarchy.py` |
| Personal CSV and printable timesheets | `timesheet_export.py` | `services/timesheets.py`, `repositories/timesheets.py` |
| Subscription purchase and renewal | `subscription_purchase.py` | `services/checkout.py`, `repositories/subscriptions.py`, `subscription_state.py` |

Membership handlers retain `projects.*` endpoint names because templates and
existing links depend on them. `register_project_routes()` attaches those
handlers to the original projects blueprint during module initialisation.
Other membership-removal handlers retain their `project_members.*` endpoints.
Shared code and calculation tests import helpers from their owning service or
repository. Route modules expose HTTP handlers rather than compatibility exports.

## How a feature should be implemented

1. Authenticate at the HTTP boundary using the shared decorator.
2. Check current project membership/ownership and the applicable subscription
   entitlement. Session subscription badges are display hints; live database
   checks and constraints enforce restricted writes.
3. Normalise and validate input in a service. Return cleaned values and errors
   so the route can redisplay the form without losing the user's input.
4. Use a repository for reusable queries. Pass the cursor, project/user IDs, and
   other required values explicitly. Bind values with `%s` parameters.
5. Keep related writes in one transaction. The handler owns commit/rollback;
   read helpers and membership repositories do not commit independently.
6. Render the page or redirect from the route. Keep HTTP responses out of new
   calculation helpers.

The existing feature modules are being retained where they already provide a
useful separation. Some large project/report/session handlers still contain
feature-specific SQL; move it when that feature changes rather than introducing
a second generic data layer alongside it.

## Access rules that must remain distinct

Visibility and permission to record work are different policies. Members,
including Viewers, may view project details. Recording time requires a current
Owner/Collaborator membership and an active project. Ownership-only actions use
the ownership query. Missing/inaccessible results keep their existing response
status; do not reveal another user's records while simplifying checks.

Membership removal records an opt-out before deleting grants, then explicitly
deletes the effective membership. This prevents grant refresh triggers from
restoring inherited access. Deleting a direct sharing grant still lets database
triggers remove its propagated grants. Historical time entries are preserved.
Invitation opt-out reversal, membership creation, and sharing-grant creation all
share the caller's rollback boundary.

## Style and verification

Use `snake_case` for Python names, descriptive feature modules, and short
docstrings. Document input shape, return values, missing-record behaviour, and
transaction ownership when these are not obvious. Explain the reason for a
permission or concurrency rule; avoid narrating every statement.

Install development tools with `python -m pip install -r requirements-dev.txt`.
Before submitting a change, run:

```text
python -m ruff check momentum app.py
python -m ruff format --check momentum app.py
python -m unittest discover -s tests
node tests/test_calendar_interactions.cjs
```

Use `python -m ruff format momentum app.py` to apply formatting. The GitHub
workflow runs the same production-source checks and automated tests. Ruff is a
development dependency; hosting only needs `requirements.txt`.

On Windows, if temporary-file tests encounter access-denied errors, set `TEMP`
and `TMP` to a writable local directory before starting Python. Do not weaken
upload tests to accommodate a restricted temporary directory.

The seven opt-in reward database tests require a configured PostgreSQL instance:

```powershell
$env:MOMENTUM_REWARD_DB_TESTS = '1'
python -m unittest tests.test_cmp2_62_rewards_database
```

Those tests create private schemas and roll their changes back. Mocked route
tests exercise permissions, validation, and responses; a browser check against
the deployed database is still required before submission.

Set `MOMENTUM_MEMBERSHIP_DB_TESTS=1` to enable the three private-schema membership
integration tests. They apply the actual nested-sharing and opt-out migrations
to minimal isolated tables, then verify trigger behaviour for removal,
independent child grants, re-invitation, hierarchy rebuilds, and rollback.
