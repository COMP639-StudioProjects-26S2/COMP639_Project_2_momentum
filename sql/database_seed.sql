-- Momentum realistic development/demo data for PostgreSQL 14+.
-- WARNING: clears Momentum application tables. Use only a disposable development DB.
-- Run database_schema.sql first. Every seeded account password is ChangeMe123!

BEGIN;
TRUNCATE TABLE time_entries, project_members, projects, users RESTART IDENTITY CASCADE;

-- Keep these stable: manual and automated tests use them.
INSERT INTO users (username, email, password_hash, first_name, last_name, description)
VALUES
    ('demo_user_1', 'demo.user.1@momentum.local',
     'scrypt:32768:8:1$sKbME8jEwjuZ3N9s$de661d834c88a7f1cb3e23e83ed6643ac6c69722554a82d515e89220a192381aa8da96ccb15047594041797cd0fe090d9a5a4795d0b69983ad0d350557d57505',
     'Demo', 'User One', 'Local test account used for owner and project-management scenarios.'),
    ('demo_user_2', 'demo.user.2@momentum.local',
     'scrypt:32768:8:1$sKbME8jEwjuZ3N9s$de661d834c88a7f1cb3e23e83ed6643ac6c69722554a82d515e89220a192381aa8da96ccb15047594041797cd0fe090d9a5a4795d0b69983ad0d350557d57505',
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
    'scrypt:32768:8:1$sKbME8jEwjuZ3N9s$de661d834c88a7f1cb3e23e83ed6643ac6c69722554a82d515e89220a192381aa8da96ccb15047594041797cd0fe090d9a5a4795d0b69983ad0d350557d57505',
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

DO $$
DECLARE
    user_total INTEGER; project_total INTEGER; individual_total INTEGER;
    shared_total INTEGER; membership_total INTEGER; entry_total INTEGER;
    shared_owner_total INTEGER; shared_non_owner_total INTEGER;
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

    IF user_total <> 50 OR project_total <> 150 OR individual_total <> 100
       OR shared_total <> 50 OR membership_total <> 250 OR entry_total <> 1500
       OR shared_owner_total <> 50 OR shared_non_owner_total <> 50 THEN
        RAISE EXCEPTION
            'Seed verification failed: users %, projects %, individual %, shared %, memberships %, entries %, shared owners %, shared non-owners %',
            user_total, project_total, individual_total, shared_total, membership_total,
            entry_total, shared_owner_total, shared_non_owner_total;
    END IF;
END;
$$;

COMMIT;

-- Expected: 50 users | 150 projects (100 individual + 50 shared)
--           250 memberships | 1,500 time entries
