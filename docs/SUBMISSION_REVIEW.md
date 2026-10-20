# Final review and GenAI evidence

## Previous feedback addressed in code

- Login protection now has one shared module instead of separate implementations
  in profile and project routes.
- Membership pages, invitations, ownership transfer, and removal now share the
  membership route module.
- Account/profile/task/time-entry validation, metric analysis, report aggregation,
  printable output, and checkout calculations have dedicated service modules.
- Reusable profile, membership, task, metric, timesheet, subscription, and
  time-entry queries have dedicated repositories with documented transaction
  ownership.
- Project access policies are centralised. Visibility, ownership, and permission
  to record work retain their deliberately different restrictions.
- Formatting and import checks are repeatable and included in continuous
  integration.

## Checks requiring the group before submission

- Verify the final deployment on the Project 2 PythonAnywhere account. Walk
  through registration/login, profile uploads, project creation and editing,
  nested sharing, ownership transfer, removal, time entry editing/calendar
  actions, task start/pause/resume/complete, metrics, reports, subscriptions,
  achievements, and rewards.
- Use Owner, Collaborator, Viewer, Free, active Trial/Premium, and expired
  accounts. Check forbidden actions by direct URL as well as hidden controls.
- Check CSV, JSON, HTML, and PDF exports, including empty results, date boundaries,
  nested project labels, and subscription limits.
- Confirm setup instructions and the deployed migration list match. Use the seed
  only on a disposable database; it replaces application data.
- In the final report, insert real figure captions below the ERD and burndown
  images using the document editor's caption tool. Check numbering and references.
- Include the deployed URL and the intended demonstration account credentials in
  the report. Keep private environment settings and API keys out of the report.
- Complete the GenAI acknowledgement with the specific tools, uses, key prompts,
  and supplied inputs. Review the evidence below and supplement it for other work
  performed by group members.

## GenAI usage evidence for this polish

Tool: OpenAI Codex.

Purpose: inspect the existing code and assessment feedback; reorganise shared
authentication, access helpers, validation, calculations, and database queries;
standardise Python source formatting; investigate failing tests; add regression
coverage; and update project documentation.

Key user prompt:

> Can you please do a detailed polish there, making sure all the functionality
> will still work and make the code looks more structural and consistent, as well
> as avoiding the mistakes for our previous assignment.

Inputs: the existing Project 2 repository on `cmp-2-polish`, the supplied
"COMP639 Group Project 2 2026 S2 v1_1 (Final) (2).pdf" assignment brief, and the
attached screenshot of Project 1 marking feedback. The feedback concerned module
ownership, separating route and core logic, function documentation, centralised
security checks, report captions, and disclosure of key GenAI prompts/inputs.

The group should describe its own review, understanding, modifications, and
deployment validation accurately. This record is evidence for the acknowledgement;
it does not replace the required report template or each member's contribution
record.

## Export and expired-task acceptance

- Standard personal/project CSV exports contain recorded `time_entries`, including
  closed task sessions. Pending tasks and open timers are planning data. Recorded
  intervals remain exportable after their task is paused, deleted, or locked.
- Verify both export permissions and Free/Premium limits against the deployment.
- After a task creator's real database subscription expires, current project
  members can still see their tasks and historical work. Creation, editing,
  starting, pausing, resuming, and completion are restricted on the server as well
  as in the interface. A current-member creator or project Owner can delete a
  locked task; unrelated collaborators and former members cannot.
- Renewing the creator restores actions according to current membership and
  archive rules. Check Owner, Collaborator, and Viewer accounts by direct URL.

The focused regression suites are `tests.test_cmp2_31_standard_csv` and
`tests.test_cmp2_32_task_expiry`.

## Latest validation: 20 October 2026

After the redundancy cleanup, all 566 Python tests passed with both opt-in
PostgreSQL suites enabled and no skips. Database tests used isolated schemas
and rolled back their changes. Lint, formatting, calendar interaction, template
compilation, repeat application creation, and diff whitespace checks passed.
All 96 URL/endpoint/method contracts match the application before cleanup.

The second pass removed obsolete patch-package documents and placeholders,
consolidated private image storage, reused live paid-feature access and plan
queries, and shared the metric-estimation calculation. Calculation tests now
import their owning services instead of depending on route compatibility exports.
Production Python source is 132 lines smaller than after the first polish pass.

PythonAnywhere and interactive browser acceptance have not been verified by this
cleanup. The group should complete the deployment checks above before submission.
