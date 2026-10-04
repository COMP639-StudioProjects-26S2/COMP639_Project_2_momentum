# CMP2-31 implementation and acceptance checklist

## Source baseline

Built from `origin/main` commit `d03aad6` contained in your uploaded ZIP.
The extracted working tree in the ZIP is on `codex/cmp2-12` and does not contain
the task foundations. Merge the current main into your feature branch first.
These feature packages are independent; neither requires merging the other.

## Authoritative Jira requirements

User Story: As a user exporting a timesheet, I want standard CSV exports to contain completed work records only so that planning items do not appear as tracked time.
Acceptance Criteria:
Standard personal and project CSV exports continue to query time_entries only and never output pending or in-progress task records.
Entries generated from task sessions use the existing CSV columns and formats and appear like manually created entries.
Existing export permissions and Premium or Free export limits remain unchanged.
A dedicated task-list export is outside this epic unless Custom Reporting is separately selected and approved.
To Do Lists
(
CMP2-24
)

## Implementation

Existing fixed personal and project CSV exporters already query `time_entries`
only. Closed task sessions use these same ordinary records, including work from
paused tasks. No filter by task status is added: recorded work must remain
exportable even when its planning task is unfinished, locked, or deleted.
Changes add explicit maintenance notes and acceptance regression tests. No new
task-list exporter, CSV columns, permission policy, or export limit is introduced.
Existing database export-limit checks on the project route are preserved.
The personal fixed exporter has no separate subscription-limit call in this
baseline; this pre-existing behavior is not changed by CMP2-31.

## Automated validation

`python -m unittest tests.test_cmp2_31_standard_csv -v`

5 new test methods; 23 targeted tests passed including the existing personal
CSV, archive/restore, and report export regression suites. Tests use mocked DB
connections and assert query boundaries, CSV output, permissions, and existing
project-limit rejection. They are not live PostgreSQL/browser acceptance tests.

## Manual acceptance

1. Create one pending task and one task with an open timer. Export personal and
   project fixed CSVs: neither planning record nor its unfinished timer appears.
2. Pause a task to save a session, then complete another session. Export again:
   the recorded intervals appear using the existing timestamp/column/duration
   format, just like a manually created entry. The paused task itself does not.
3. Check the existing Free/Premium export policy and permissions on both export
   paths. A non-member must not export a project. Verify limits separately in
   your database; the automated suite preserves the existing project guard.
4. Check that fixed CSV export has no separate task-list export option.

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
