# CMP2-32 implementation and acceptance checklist

## Source baseline

Built from `origin/main` commit `d03aad6` contained in your uploaded ZIP.
The extracted working tree in the ZIP is on `codex/cmp2-12` and does not contain
the task foundations. Merge the current main into your feature branch first.
These feature packages are independent; neither requires merging the other.

## Authoritative Jira requirements

User Story: As a user whose subscription has expired, I want my existing tasks to remain accessible so that I do not lose planning records while Premium actions are restricted.
Acceptance Criteria:
When a task creator no longer has an active Premium or Trial subscription, their tasks remain visible to current project members.
The expired user cannot create new tasks.
Their existing tasks cannot be edited, started, paused, resumed, or completed; the client disables the actions and the server rejects direct requests.
The task creator and project Owner may delete a locked task, subject to current project membership.
Previously generated time entries remain unchanged in timelines, reports, and CSV exports.

## Implementation

Reuse the existing `subscription_tier_at` database checks, task soft deletion,
and `sql/005_todo_list.sql` triggers. Move the creator entitlement check before
rendering the edit form, so GET and POST requests are both blocked after expiry.
Task work marks locked tasks visibly, disables work/edit controls, preserves
recorded-time links, and uses the database-backed creation permission for its
Create task button. A locked task can be deleted by its current-member creator
(including a creator now demoted to Viewer) or current project Owner. Other
members and former members cannot delete it. This cleanup exception also permits
a locked task in an archived project to be deleted; active-task archive and role
restrictions stay unchanged.

No new SQL migration is required for this feature. The existing main database
setup including `005_todo_list.sql` must already be applied. That migration
protects task writes, soft deletion, and historical entries. Do not recreate or
reseed your database to install these patches.

Blocked authenticated action requests retain the application's existing
redirect + warning behavior; they do not mutate tasks, sessions, or time entries.
Unauthorized membership/role requests return HTTP 403.

## Automated validation

`python -m unittest tests.test_cmp2_32_task_expiry -v`

7 new test methods; 43 targeted tests passed including existing CMP2-25/26/27/29/30
suites. Tests use mocked DB connections; they are not live PostgreSQL/browser
acceptance tests. The stale Premium-session case checks creation against the DB,
and action tests ensure no writes or generated entries after creator expiry.

Full suite: 370 tests ran, 369 passed and 1 failed in the pre-existing CMP2-34
Custom Reporting access test (expected 403, actual 200). The same failure was
reproduced on the unmodified `origin/main` baseline; CMP2-32 does not change that
route. This unrelated issue is not repaired in these feature packages.

## Manual acceptance

1. With an active Trial/Premium creator, create pending, paused, and completed
   tasks. Record at least one completed work interval; save the export before
   expiry for comparison.
2. Make the creator's real subscription expire in your test DB. Use the existing
   `subscription_tier_at(creator_user_id)` to confirm it now evaluates to Free.
   Changing only a display/session status is insufficient.
3. As current Owner, Collaborator, and Viewer, open Tasks and Task work. Existing
   task titles, descriptions, and recorded work remain visible. Start, pause,
   resume, complete, and edit are disabled/unavailable on locked tasks. Create
   task is unavailable to the expired creator.
4. Request the task edit URL directly and submit the create/edit/start/pause/
   resume/complete URLs directly. Confirm the application refuses the action
   with a warning and changes no task/session/time-entry records.
5. As the current-member creator or project Owner, delete a locked task. It is
   soft-deleted; previously generated time entries remain in timelines, reports,
   and CSVs. Other collaborators/viewers cannot delete another creator's task;
   after membership removal the creator cannot view or delete it either.
6. Renew the creator's entitlement: existing undeleted tasks become actionable
   again according to the original role/archive rules.

## Installation and publishing

1. In GitHub Desktop ensure Changes is empty. Fetch origin, switch to main and
   Pull origin. Switch to this feature branch, then Branch > Merge into current
   branch > main. Resolve any pre-existing conflicts before installing.
2. Extract this package OUTSIDE your repository. In the repository's VS Code
   PowerShell terminal, run `git apply --check "C:\path\CMP2-NN.patch"`, using this
   package's actual patch name/path. If it succeeds, run
   `git apply "C:\path\CMP2-NN.patch"`. If it fails, do not overwrite newer code;
   the current main needs the patch rebased. An untracked file with the same
   filename also causes an apply failure and must be reviewed first.
3. `changed_files/` contains the final files with their original relative paths
   for review, or manual installation ONLY when the source files match this
   package's baseline. Do not copy `.git`, `.env`, or the whole project ZIP.
4. Run the feature's test command above using your activated `.venv`.
5. Return to GitHub Desktop. Verify ONLY this feature's files appear, enter a
   commit summary, click Commit to this branch, then Publish branch (or Push
   origin if already published). Publishing uploads the branch; it does not
   merge it into main. Create a separate pull request to main for each feature.
6. Commit and publish this branch before switching to the other. Install only
   the package that matches the selected feature branch.
