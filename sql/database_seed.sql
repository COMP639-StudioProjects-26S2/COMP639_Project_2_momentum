-- Momentum realistic development/demo data for PostgreSQL 14+.
-- WARNING: clears Momentum application tables. Use only a disposable development DB.
-- Run database_schema.sql and feature migrations 003, 005-011 first.
-- Run 004_gamification.sql after this seed so its demo awards can use these users.
-- Every seeded account password is Momentum123!

BEGIN;
TRUNCATE TABLE time_entries, project_members, projects, users RESTART IDENTITY CASCADE;

-- Keep these stable: manual and automated tests use them.
INSERT INTO users (username, email, password_hash, first_name, last_name, description)
VALUES
    ('demo_user_1', 'demo.user.1@momentum.local',
     'scrypt:32768:8:1$3X8XOnaAb5ewlqds$300b822d20ba59d8ef7f34bbf7e53ac10fe2845bae4abb5c47c8148df8beb5284cc7b264304f4539aa30610673d7ad5a6ef80a0bb87951d05919e3faaccc2179',
     'Demo', 'User One', 'Local test account used for owner and project-management scenarios.'),
    ('demo_user_2', 'demo.user.2@momentum.local',
     'scrypt:32768:8:1$3X8XOnaAb5ewlqds$300b822d20ba59d8ef7f34bbf7e53ac10fe2845bae4abb5c47c8148df8beb5284cc7b264304f4539aa30610673d7ad5a6ef80a0bb87951d05919e3faaccc2179',
     'Demo', 'User Two', 'Local test account used for collaborator and access-control scenarios.');

-- 48 further plausible people for useful membership and report demonstrations.
WITH people(first_name, last_name, description) AS (
    VALUES
        ('Sean', 'Hall', 'Research assistant balancing fieldwork, analysis, and reporting.'),
        ('Scott', 'Little', 'Product coordinator focused on planning and stakeholder follow-up.'),
        ('Aroha', 'Ngata', 'Community coordinator organising volunteer and outreach work.'),
        ('Maya', 'Patel', 'UX designer documenting user research and interface decisions.'),
        ('Ethan', 'Walker', 'Software developer working across application and data tasks.'),
        ('Isla', 'Thompson', 'Communications adviser preparing campaign and event material.'),
        ('Liam', 'Chen', 'Data analyst maintaining dashboards and quality checks.'),
        ('Sophie', 'Martin', 'Programme administrator coordinating schedules and approvals.'),
        ('Noah', 'Williams', 'Graduate researcher managing literature reviews and experiments.'),
        ('Olivia', 'Brown', 'Operations coordinator improving team processes and documentation.'),
        ('Jack', 'Taylor', 'Business analyst supporting requirements and release planning.'),
        ('Grace', 'Wilson', 'Student mentor coordinating peer-learning activities.'),
        ('Arjun', 'Singh', 'Systems developer supporting integrations and technical discovery.'),
        ('Zoe', 'Campbell', 'Project officer preparing governance packs and progress updates.'),
        ('Daniel', 'King', 'Finance assistant tracking budgets, invoices, and reconciliations.'),
        ('Hana', 'Rangi', 'Environmental planner coordinating consultation and site notes.'),
        ('Leo', 'Roberts', 'Content producer planning accessible digital resources.'),
        ('Amelia', 'Clark', 'Service designer mapping customer journeys and improvements.'),
        ('Finn', 'Murray', 'Laboratory technician scheduling equipment and sample processing.'),
        ('Ruby', 'James', 'Events assistant managing suppliers, run sheets, and registrations.'),
        ('Caleb', 'Young', 'QA tester documenting scenarios and regression results.'),
        ('Ella', 'Green', 'Policy intern researching evidence and drafting briefings.'),
        ('Mason', 'Cooper', 'Support specialist improving knowledge-base articles.'),
        ('Priya', 'Shah', 'Marketing coordinator planning newsletters and campaign assets.'),
        ('Thomas', 'Reid', 'Infrastructure analyst reviewing service requests and risks.'),
        ('Lucy', 'Bennett', 'Teaching assistant preparing workshop and marking resources.'),
        ('Isaac', 'Bell', 'Research coordinator arranging participant sessions and consent records.'),
        ('Chloe', 'Adams', 'Customer-success adviser tracking onboarding actions.'),
        ('Ben', 'Foster', 'Operations analyst reviewing workflow and performance data.'),
        ('Mia', 'Stewart', 'Communications intern editing web and social content.'),
        ('Henry', 'Price', 'Developer advocate maintaining examples and release notes.'),
        ('Nina', 'Kaur', 'Project accountant preparing monthly forecast updates.'),
        ('Oscar', 'Hughes', 'Field coordinator organising travel and safety documentation.'),
        ('Eva', 'Morgan', 'Digital librarian curating records and metadata.'),
        ('Sam', 'Fraser', 'Graduate developer building small internal tools.'),
        ('Layla', 'Ward', 'Wellbeing coordinator planning staff engagement activities.'),
        ('Max', 'Harris', 'Data engineer validating imports and scheduled jobs.'),
        ('Ivy', 'Collins', 'Research assistant coding interview and survey responses.'),
        ('Jacob', 'Brooks', 'Service desk lead coordinating incident follow-up.'),
        ('Freya', 'Mitchell', 'Learning designer preparing online course content.'),
        ('Oliver', 'Gray', 'Business development assistant preparing partnership material.'),
        ('Talia', 'White', 'Community researcher synthesising feedback themes.'),
        ('George', 'Parker', 'Technical writer maintaining process and deployment guides.'),
        ('Anika', 'Rao', 'Programme evaluator maintaining outcome and survey records.'),
        ('Luke', 'Sullivan', 'Web developer improving accessibility and page performance.'),
        ('Harper', 'Davis', 'Office manager coordinating facilities and team events.'),
        ('Rohan', 'Mehta', 'Data visualisation specialist preparing reporting views.'),
        ('Kai', 'Te Aho', 'Partnerships coordinator supporting iwi and community engagement.')
)
INSERT INTO users (username, email, password_hash, first_name, last_name, description)
SELECT
    lower(replace(first_name || '.' || last_name, ' ', '.')),
    lower(replace(first_name || '.' || last_name, ' ', '.')) || '@momentum.local',
    'scrypt:32768:8:1$3X8XOnaAb5ewlqds$300b822d20ba59d8ef7f34bbf7e53ac10fe2845bae4abb5c47c8148df8beb5284cc7b264304f4539aa30610673d7ad5a6ef80a0bb87951d05919e3faaccc2179',
    first_name, last_name, description
FROM people;

-- Two private workspaces per person: 100 realistic non-shared projects.
WITH personal_work AS (
    SELECT
        project_number,
        ((project_number - 1) / 2 + 1)::INTEGER AS owner_user_id,
        (ARRAY[
            'weekly priorities', 'research notes', 'professional development plan',
            'budget and purchasing log', 'meeting follow-up', 'process improvement notes',
            'portfolio refresh', 'stakeholder preparation', 'quality checklist',
            'semester planning'
        ])[((project_number - 1) % 10) + 1] AS focus
    FROM generate_series(1, 100) AS project_number
)
INSERT INTO projects (name, description)
SELECT
    format('%s %s - %s', u.first_name, u.last_name, pw.focus),
    format('Private workspace for %s %s to organise %s and record focused work.',
           u.first_name, u.last_name, pw.focus)
FROM personal_work AS pw
JOIN users AS u ON u.user_id = pw.owner_user_id;

-- One shared initiative per user: 50 practical, cross-functional projects.
WITH shared_work AS (
    SELECT project_number, (ARRAY[
        'Student orientation programme', 'Community garden volunteer roster',
        'Accessibility audit follow-up', 'Research data management workshop',
        'Open day event coordination', 'Sustainability reporting dashboard',
        'Peer mentoring resource library', 'Website content refresh',
        'Laboratory equipment booking review', 'Staff wellbeing challenge',
        'Fieldwork safety handbook update', 'Alumni engagement campaign',
        'Digital records clean-up', 'Industry partnership briefing series',
        'Library study-space improvement', 'Customer onboarding playbook',
        'Campus transport survey analysis', 'Community consultation summary',
        'Learning analytics pilot', 'Volunteer induction update',
        'Emergency response tabletop exercise', 'Research poster showcase',
        'Grant application preparation', 'Service desk knowledge-base refresh',
        'Data quality improvement sprint', 'Student feedback action plan',
        'Health and safety committee actions', 'Regional workshop logistics',
        'Environmental monitoring report', 'Procurement process review',
        'Digital accessibility training', 'Annual report evidence register',
        'New staff welcome programme', 'Research participant scheduling',
        'Community newsletter production', 'Project governance template update',
        'Facilities maintenance planning', 'Cybersecurity awareness campaign',
        'Course resource migration', 'Stakeholder interview synthesis',
        'Volunteer recognition event', 'Mobile-friendly forms project',
        'Budget forecast improvement', 'Student support referral guide',
        'Research methods seminar series', 'Service improvement backlog',
        'Partnership contact database tidy-up', 'Climate action communications',
        'Quality assurance evidence pack', 'Year-end planning retreat'
    ])[project_number] AS name
    FROM generate_series(1, 50) AS project_number
)
INSERT INTO projects (name, description)
SELECT name, format('%s is a shared initiative with a small cross-functional team, clear actions, and recorded progress.', name)
FROM shared_work;

-- All projects have one owner. Every user owns one shared project and has
-- collaborator/viewer access to another shared project.
INSERT INTO project_members (project_id, user_id, role)
SELECT project_id, ((project_id - 1) / 2 + 1)::INTEGER, 'owner'::project_role
FROM projects WHERE project_id BETWEEN 1 AND 100;

INSERT INTO project_members (project_id, user_id, role)
SELECT project_id, project_id - 100, 'owner'::project_role
FROM projects WHERE project_id BETWEEN 101 AND 150;

INSERT INTO project_members (project_id, user_id, role)
SELECT project_id, ((project_id - 100) % 50) + 1, 'collaborator'::project_role
FROM projects WHERE project_id BETWEEN 101 AND 150;

INSERT INTO project_members (project_id, user_id, role)
SELECT project_id, ((project_id - 85) % 50) + 1, 'viewer'::project_role
FROM projects WHERE project_id BETWEEN 101 AND 150;

-- Thirty varied, non-overlapping entries per user = 1,500 entries. Dates span
-- January to September and times remain within normal working-day hours.
WITH entry_plan AS (
    SELECT
        u.user_id,
        occurrence,
        CASE occurrence % 3
            WHEN 1 THEN ((u.user_id - 1) * 2) + ((occurrence % 2) + 1)
            WHEN 2 THEN 100 + ((u.user_id + 48) % 50) + 1
            ELSE 100 + u.user_id
        END AS project_id,
        TIMESTAMPTZ '2026-01-12 08:30:00+13'
            + ((occurrence - 1) * 8 + ((u.user_id - 1) % 5)) * INTERVAL '1 day'
            + ((u.user_id - 1) % 4) * INTERVAL '90 minutes' AS start_timestamp,
        (ARRAY[
            'Planning', 'Research', 'Design', 'Development', 'Testing',
            'Documentation', 'Stakeholder meeting', 'Data analysis',
            'Quality review', 'Follow-up'
        ])[((occurrence - 1) % 10) + 1] AS activity,
        (ARRAY[
            'Reviewed priorities and prepared the next set of actions',
            'Read source material and captured concise notes',
            'Drafted a practical approach and checked assumptions',
            'Completed an incremental implementation task',
            'Ran checks and recorded outcomes for follow-up',
            'Updated the working guide with the latest decisions',
            'Met with the project group and confirmed responsibilities',
            'Cleaned source data and reviewed emerging patterns',
            'Checked completed work against agreed criteria',
            'Organised outstanding actions and communicated the next steps'
        ])[((occurrence - 1) % 10) + 1] AS note,
        (ARRAY[45, 60, 75, 90, 120])[((occurrence - 1) % 5) + 1] AS duration_minutes
    FROM users AS u
    CROSS JOIN generate_series(1, 30) AS occurrence
)
INSERT INTO time_entries (project_id, user_id, start_timestamp, end_timestamp, activity, description)
SELECT project_id, user_id, start_timestamp,
       start_timestamp + duration_minutes * INTERVAL '1 minute',
       activity, note || '.'
FROM entry_plan;

-- ---------------------------------------------------------------------------
-- Project 2 demonstration data
-- ---------------------------------------------------------------------------

-- Materialise the direct collaborator/viewer memberships in the grant model
-- introduced by CMP2-51. Owners remain represented by project_members only.
INSERT INTO project_member_grants
    (source_project_id, project_id, user_id, role, share_subprojects)
SELECT project_id, project_id, user_id, role, FALSE
FROM project_members
WHERE role <> 'owner'
ON CONFLICT (source_project_id, project_id, user_id) DO UPDATE
SET role = EXCLUDED.role,
    share_subprojects = EXCLUDED.share_subprojects;

-- Stable subscription examples for access-control demonstrations. User 3 is
-- initially active so historical Premium-feature records can be created; the
-- account is expired only after those records have been seeded below.
DO $$
BEGIN
    PERFORM complete_simulated_subscription_purchase(
        1, 'annual', 'NZ', 'SEED-PREMIUM-0001', 'seed-premium-user-1'
    );
    PERFORM start_premium_trial(2);
END;
$$;

INSERT INTO user_subscriptions
    (user_id, status, trial_used, trial_started_at, trial_ends_at)
VALUES
    (3, 'trial', TRUE,
     CURRENT_TIMESTAMP - INTERVAL '20 days',
     CURRENT_TIMESTAMP + INTERVAL '10 days');

-- A compact hierarchy owned by entitled users. It provides useful paths for
-- project selection, reports, and export demonstrations without changing the
-- wider 150-project data set.
UPDATE projects SET parent_project_id = 1 WHERE project_id = 2;
UPDATE projects SET parent_project_id = 2 WHERE project_id = 101;
UPDATE projects SET parent_project_id = 3 WHERE project_id = 4;

-- To-do examples cover the main visible states and valid assignment rules.
INSERT INTO todo_tasks
    (project_id, created_by_user_id, assigned_to_user_id, title, description,
     due_date, status)
VALUES
    (1, 1, 1, 'Prepare Sprint demonstration',
     'Confirm the demonstration flow and prepare realistic sample data.',
     CURRENT_DATE + 3, 'pending'),
    (101, 1, 2, 'Review accessibility findings',
     'Review the findings and record the agreed follow-up actions.',
     CURRENT_DATE + 7, 'in_progress'),
    (3, 2, 2, 'Summarise participant feedback',
     'Group the feedback themes and prepare a concise project summary.',
     CURRENT_DATE - 2, 'pending'),
    (1, 1, 1, 'Publish completed planning notes',
     'Finalise and publish the agreed planning notes for the project team.',
     CURRENT_DATE - 1, 'in_progress'),
    (5, 3, 3, 'Classify archived research sources',
     'Review and classify the remaining research sources for future reporting.',
     CURRENT_DATE + 5, 'pending');

-- Reuse one valid historical entry to demonstrate a completed timed task. The
-- session and generated Time Entry describe the same member and interval.
WITH selected_entry AS (
    SELECT te.time_entry_id, task.task_id
    FROM time_entries AS te
    CROSS JOIN LATERAL (
        SELECT task_id
        FROM todo_tasks
        WHERE title = 'Publish completed planning notes'
    ) AS task
    WHERE te.project_id = 1 AND te.user_id = 1
    ORDER BY te.start_timestamp
    LIMIT 1
)
UPDATE time_entries AS te
SET todo_task_id = selected_entry.task_id
FROM selected_entry
WHERE te.time_entry_id = selected_entry.time_entry_id;

INSERT INTO todo_task_sessions
    (task_id, user_id, started_at, ended_at, time_entry_id)
SELECT todo_task_id, user_id, start_timestamp, end_timestamp, time_entry_id
FROM time_entries
WHERE todo_task_id IS NOT NULL;

UPDATE todo_tasks AS task
SET status = 'completed',
    completed_at = linked_entry.end_timestamp
FROM time_entries AS linked_entry
WHERE linked_entry.todo_task_id = task.task_id
  AND task.title = 'Publish completed planning notes';

-- Personal Metrics plus enough history to make the history page, estimator,
-- visualisation, and optional task target immediately demonstrable.
INSERT INTO metric_definitions (user_id, name, unit, description)
VALUES
    (1, 'Pages written', 'pages',
     'Number of polished pages completed during a work session.'),
    (1, 'Reviews completed', 'reviews',
     'Number of review items completed during a work session.'),
    (2, 'Survey responses processed', 'responses',
     'Number of participant responses processed during analysis.'),
    (3, 'Sources classified', 'sources',
     'Number of research sources classified during a work session.');

WITH ranked_entries AS (
    SELECT time_entry_id,
           ROW_NUMBER() OVER (ORDER BY start_timestamp DESC, time_entry_id DESC) AS sequence
    FROM time_entries
    WHERE user_id = 1
)
INSERT INTO time_entry_metric_values (time_entry_id, metric_id, value)
SELECT ranked.time_entry_id, metric.metric_id, 18 + ranked.sequence * 3
FROM ranked_entries AS ranked
CROSS JOIN metric_definitions AS metric
WHERE ranked.sequence <= 12
  AND metric.user_id = 1
  AND metric.name = 'Pages written';

WITH ranked_entries AS (
    SELECT time_entry_id,
           ROW_NUMBER() OVER (ORDER BY start_timestamp DESC, time_entry_id DESC) AS sequence
    FROM time_entries
    WHERE user_id = 1
)
INSERT INTO time_entry_metric_values (time_entry_id, metric_id, value)
SELECT ranked.time_entry_id, metric.metric_id, 1 + (ranked.sequence % 4)
FROM ranked_entries AS ranked
CROSS JOIN metric_definitions AS metric
WHERE ranked.sequence <= 6
  AND metric.user_id = 1
  AND metric.name = 'Reviews completed';

WITH ranked_entries AS (
    SELECT time_entry_id,
           ROW_NUMBER() OVER (ORDER BY start_timestamp DESC, time_entry_id DESC) AS sequence
    FROM time_entries
    WHERE user_id = 2
)
INSERT INTO time_entry_metric_values (time_entry_id, metric_id, value)
SELECT ranked.time_entry_id, metric.metric_id, 25 + ranked.sequence * 4
FROM ranked_entries AS ranked
CROSS JOIN metric_definitions AS metric
WHERE ranked.sequence <= 8
  AND metric.user_id = 2
  AND metric.name = 'Survey responses processed';

WITH ranked_entries AS (
    SELECT time_entry_id,
           ROW_NUMBER() OVER (ORDER BY start_timestamp DESC, time_entry_id DESC) AS sequence
    FROM time_entries
    WHERE user_id = 3
)
INSERT INTO time_entry_metric_values (time_entry_id, metric_id, value)
SELECT ranked.time_entry_id, metric.metric_id, 12 + ranked.sequence * 2
FROM ranked_entries AS ranked
CROSS JOIN metric_definitions AS metric
WHERE ranked.sequence <= 8
  AND metric.user_id = 3
  AND metric.name = 'Sources classified';

INSERT INTO todo_task_metric_targets
    (task_id, metric_id, target_value, estimate_user_id, history_mode)
SELECT task.task_id, metric.metric_id, 120, 1, 'latest_10'
FROM todo_tasks AS task
CROSS JOIN metric_definitions AS metric
WHERE task.title = 'Prepare Sprint demonstration'
  AND metric.user_id = 1
  AND metric.name = 'Pages written';

INSERT INTO todo_task_metric_targets
    (task_id, metric_id, target_value, estimate_user_id, history_mode)
SELECT task.task_id, metric.metric_id, 60, 3, 'latest_10'
FROM todo_tasks AS task
CROSS JOIN metric_definitions AS metric
WHERE task.title = 'Classify archived research sources'
  AND metric.user_id = 3
  AND metric.name = 'Sources classified';

-- Labels demonstrate personal classification and multiple-label assignment.
INSERT INTO labels (user_id, name)
VALUES
    (1, 'Deep work'),
    (1, 'Client work'),
    (1, 'Administration'),
    (2, 'Research'),
    (2, 'Follow-up'),
    (3, 'Classification'),
    (3, 'Archive review');

WITH ranked_entries AS (
    SELECT time_entry_id,
           ROW_NUMBER() OVER (ORDER BY start_timestamp DESC, time_entry_id DESC) AS sequence
    FROM time_entries
    WHERE user_id = 1
), selected_labels AS (
    SELECT label_id, name FROM labels WHERE user_id = 1
)
INSERT INTO time_entry_labels (time_entry_id, label_id)
SELECT ranked.time_entry_id, label.label_id
FROM ranked_entries AS ranked
JOIN selected_labels AS label
  ON label.name = CASE ranked.sequence % 3
      WHEN 1 THEN 'Client work'
      WHEN 2 THEN 'Deep work'
      ELSE 'Administration'
  END
WHERE ranked.sequence <= 12;

WITH ranked_entries AS (
    SELECT time_entry_id,
           ROW_NUMBER() OVER (ORDER BY start_timestamp DESC, time_entry_id DESC) AS sequence
    FROM time_entries
    WHERE user_id = 2
), selected_labels AS (
    SELECT label_id, name FROM labels WHERE user_id = 2
)
INSERT INTO time_entry_labels (time_entry_id, label_id)
SELECT ranked.time_entry_id, label.label_id
FROM ranked_entries AS ranked
JOIN selected_labels AS label
  ON label.name = CASE ranked.sequence % 2
      WHEN 0 THEN 'Research'
      ELSE 'Follow-up'
  END
WHERE ranked.sequence <= 8;

WITH ranked_entries AS (
    SELECT time_entry_id,
           ROW_NUMBER() OVER (ORDER BY start_timestamp DESC, time_entry_id DESC) AS sequence
    FROM time_entries
    WHERE user_id = 3
), selected_labels AS (
    SELECT label_id, name FROM labels WHERE user_id = 3
)
INSERT INTO time_entry_labels (time_entry_id, label_id)
SELECT ranked.time_entry_id, label.label_id
FROM ranked_entries AS ranked
JOIN selected_labels AS label
  ON label.name = CASE ranked.sequence % 2
      WHEN 0 THEN 'Classification'
      ELSE 'Archive review'
  END
WHERE ranked.sequence <= 6;

-- A few entries intentionally carry two labels to demonstrate multi-select.
WITH ranked_entries AS (
    SELECT time_entry_id,
           ROW_NUMBER() OVER (ORDER BY start_timestamp DESC, time_entry_id DESC) AS sequence
    FROM time_entries
    WHERE user_id = 1
)
INSERT INTO time_entry_labels (time_entry_id, label_id)
SELECT ranked.time_entry_id, label.label_id
FROM ranked_entries AS ranked
CROSS JOIN labels AS label
WHERE ranked.sequence <= 4
  AND label.user_id = 1
  AND label.name = 'Deep work'
ON CONFLICT (time_entry_id, label_id) DO NOTHING;

-- Expire user 3 only after its historical task, Metric, target, and Label data
-- has been created. The guard normally makes trial dates immutable; disabling
-- it inside this controlled seed transaction creates the deliberate expiry
-- fixture without weakening the production rule.
ALTER TABLE user_subscriptions
    DISABLE TRIGGER user_subscriptions_guard_trial;
UPDATE user_subscriptions
SET trial_started_at = CURRENT_TIMESTAMP - INTERVAL '32 days',
    trial_ends_at = CURRENT_TIMESTAMP - INTERVAL '1 day'
WHERE user_id = 3 AND status = 'trial';
ALTER TABLE user_subscriptions
    ENABLE TRIGGER user_subscriptions_guard_trial;

DO $$
DECLARE
    user_total INTEGER; project_total INTEGER; individual_total INTEGER;
    shared_total INTEGER; membership_total INTEGER; entry_total INTEGER;
    shared_owner_total INTEGER; shared_non_owner_total INTEGER;
    active_subscription_total INTEGER; expired_trial_total INTEGER;
    task_total INTEGER; completed_task_total INTEGER;
    metric_total INTEGER; metric_value_total INTEGER;
    label_total INTEGER; labelled_entry_total INTEGER;
    nested_project_total INTEGER; grant_total INTEGER;
BEGIN
    SELECT COUNT(*) INTO user_total FROM users;
    SELECT COUNT(*) INTO project_total FROM projects;
    SELECT COUNT(*) INTO individual_total FROM projects WHERE project_id BETWEEN 1 AND 100;
    SELECT COUNT(*) INTO shared_total FROM projects WHERE project_id BETWEEN 101 AND 150;
    SELECT COUNT(*) INTO membership_total FROM project_members;
    SELECT COUNT(*) INTO entry_total FROM time_entries;
    SELECT COUNT(DISTINCT user_id) INTO shared_owner_total
    FROM project_members WHERE project_id BETWEEN 101 AND 150 AND role = 'owner';
    SELECT COUNT(DISTINCT user_id) INTO shared_non_owner_total
    FROM project_members WHERE project_id BETWEEN 101 AND 150 AND role IN ('collaborator', 'viewer');

    SELECT COUNT(*) INTO active_subscription_total
    FROM users WHERE subscription_tier_at(user_id) IN ('trial', 'premium');
    SELECT COUNT(*) INTO expired_trial_total
    FROM user_subscriptions
    WHERE status = 'trial' AND subscription_tier_at(user_id) = 'free';
    SELECT COUNT(*) INTO task_total FROM todo_tasks;
    SELECT COUNT(*) INTO completed_task_total FROM todo_tasks WHERE status = 'completed';
    SELECT COUNT(*) INTO metric_total FROM metric_definitions;
    SELECT COUNT(*) INTO metric_value_total FROM time_entry_metric_values;
    SELECT COUNT(*) INTO label_total FROM labels;
    SELECT COUNT(DISTINCT time_entry_id) INTO labelled_entry_total FROM time_entry_labels;
    SELECT COUNT(*) INTO nested_project_total FROM projects WHERE parent_project_id IS NOT NULL;
    SELECT COUNT(*) INTO grant_total FROM project_member_grants;

    IF user_total <> 50 OR project_total <> 150 OR individual_total <> 100
       OR shared_total <> 50 OR membership_total <> 250 OR entry_total <> 1500
       OR shared_owner_total <> 50 OR shared_non_owner_total <> 50
       OR active_subscription_total <> 2 OR expired_trial_total <> 1
       OR task_total <> 5 OR completed_task_total <> 1
       OR metric_total <> 4 OR metric_value_total <> 34
       OR label_total <> 7 OR labelled_entry_total <> 26
       OR nested_project_total <> 3 OR grant_total <> 100 THEN
        RAISE EXCEPTION
            'Seed verification failed: users %, projects %, individual %, shared %, memberships %, entries %, shared owners %, shared non-owners %, active subscriptions %, expired trials %, tasks %, completed tasks %, metrics %, metric values %, labels %, labelled entries %, nested projects %, grants %',
            user_total, project_total, individual_total, shared_total, membership_total,
            entry_total, shared_owner_total, shared_non_owner_total,
            active_subscription_total, expired_trial_total, task_total,
            completed_task_total, metric_total, metric_value_total, label_total,
            labelled_entry_total, nested_project_total, grant_total;
    END IF;
END;
$$;

COMMIT;

-- Expected: 50 users | 150 projects (100 individual + 50 shared)
--           250 memberships | 1,500 time entries | 100 direct grants
--           2 active paid/trial accounts | 1 expired trial
--           5 tasks | 4 Metrics | 34 Metric values | 7 Labels
