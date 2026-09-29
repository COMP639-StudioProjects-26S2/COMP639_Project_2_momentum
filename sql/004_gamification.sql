-- Gamification epic (CMP2-2 and CMP2-13 through CMP2-22), PostgreSQL 14+.
-- Apply after database_schema.sql and database_seed.sql on an existing database.

BEGIN;

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS is_admin BOOLEAN NOT NULL DEFAULT FALSE;

-- Five stable seeded accounts can exercise the administration workflow. The
-- seed gives each of these accounts the documented local test password.
UPDATE users
SET is_admin = TRUE
WHERE username IN (
    'demo_user_1',
    'demo_user_2',
    'liam.chen',
    'sophie.martin',
    'caleb.young'
);

CREATE TABLE IF NOT EXISTS achievement_definitions (
    achievement_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(120) NOT NULL,
    description TEXT NOT NULL,
    icon_path VARCHAR(500) NOT NULL,
    trigger_type VARCHAR(50) NOT NULL,
    target_value NUMERIC(12,2),
    points INTEGER NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT achievement_definitions_code_not_blank CHECK (btrim(code) <> ''),
    CONSTRAINT achievement_definitions_name_not_blank CHECK (btrim(name) <> ''),
    CONSTRAINT achievement_definitions_description_not_blank CHECK (btrim(description) <> ''),
    CONSTRAINT achievement_definitions_icon_not_blank CHECK (btrim(icon_path) <> ''),
    CONSTRAINT achievement_definitions_trigger_not_blank CHECK (btrim(trigger_type) <> ''),
    CONSTRAINT achievement_definitions_target_positive CHECK (
        target_value IS NULL OR target_value > 0
    ),
    CONSTRAINT achievement_definitions_points_nonnegative CHECK (points >= 0)
);

CREATE UNIQUE INDEX IF NOT EXISTS achievement_definitions_code_ci_unique
    ON achievement_definitions (LOWER(code));
CREATE UNIQUE INDEX IF NOT EXISTS achievement_definitions_name_ci_unique
    ON achievement_definitions (LOWER(name));

DROP TRIGGER IF EXISTS achievement_definitions_set_updated_at ON achievement_definitions;
CREATE TRIGGER achievement_definitions_set_updated_at
BEFORE UPDATE ON achievement_definitions
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- The shared catalogue covers starter actions plus reusable progress, goal,
-- and weekday-streak milestones required by the remaining gamification
-- tickets. Administrators can create further definitions from these trigger
-- types without another schema change. ON CONFLICT makes reruns safe.
INSERT INTO achievement_definitions
    (code, name, description, icon_path, trigger_type, target_value, points)
VALUES
    ('first_project', 'First Project',
     'Create your first project and begin organising your work.',
     '/static/images/achievements/folder-check.svg',
     'owned_projects', 1, 10),
    ('first_time_entry', 'First Time Entry',
     'Complete your first valid time entry.',
     '/static/images/achievements/clock-history.svg',
     'completed_time_entries', 1, 10),
    ('detailed_tracker', 'Detailed Tracker',
     'Complete ten valid time entries and establish a tracking habit.',
     '/static/images/achievements/calendar2-check.svg',
     'completed_time_entries', 10, 25),
    ('clear_communicator', 'Clear Communicator',
     'Complete a time entry with a description of at least 20 characters.',
     '/static/images/achievements/chat-left-text.svg',
     'meaningful_descriptions', 1, 10),
    ('description_habit', 'Description Habit',
     'Complete ten time entries with meaningful descriptions.',
     '/static/images/achievements/journal-text.svg',
     'meaningful_descriptions', 10, 25),
    ('first_hour', 'First Hour',
     'Track your first 60 minutes of work.',
     '/static/images/achievements/hourglass-split.svg',
     'tracked_minutes', 60, 10),
    ('ten_hours', 'Ten Hours Tracked',
     'Accumulate ten hours of valid tracked time.',
     '/static/images/achievements/stopwatch.svg',
     'tracked_minutes', 600, 40),
    ('project_explorer', 'Project Explorer',
     'Record time against two different projects.',
     '/static/images/achievements/folder2-open.svg',
     'distinct_projects_tracked', 2, 15),
    ('project_adventurer', 'Project Adventurer',
     'Record time against five different projects.',
     '/static/images/achievements/map.svg',
     'distinct_projects_tracked', 5, 35),
    ('getting_into_rhythm', 'Getting into Rhythm',
     'Record time on three distinct days.',
     '/static/images/achievements/calendar3.svg',
     'distinct_tracking_days', 3, 15),
    ('weekly_momentum', 'Weekly Momentum',
     'Record time on five distinct days in the same Monday-to-Sunday week.',
     '/static/images/achievements/calendar-week.svg',
     'weekly_distinct_tracking_days', 5, 25),
    ('fifty_entries', 'Fifty Entries',
     'Complete fifty valid time entries.',
     '/static/images/achievements/list-check.svg',
     'completed_time_entries', 50, 50),
    ('hundred_entries', 'Century of Entries',
     'Complete one hundred valid time entries.',
     '/static/images/achievements/award.svg',
     'completed_time_entries', 100, 100),
    ('first_daily_goal', 'Daily Goal Getter',
     'Complete a personal daily tracking goal.',
     '/static/images/achievements/bullseye.svg',
     'daily_goal_completions', 1, 15),
    ('ten_daily_goals', 'Daily Goal Champion',
     'Complete ten personal daily tracking goals.',
     '/static/images/achievements/trophy.svg',
     'daily_goal_completions', 10, 50),
    ('first_weekly_goal', 'Weekly Goal Getter',
     'Complete a personal weekly tracking goal.',
     '/static/images/achievements/calendar-check.svg',
     'weekly_goal_completions', 1, 25),
    ('four_weekly_goals', 'Monthly Momentum',
     'Complete four personal weekly tracking goals.',
     '/static/images/achievements/calendar2-heart.svg',
     'weekly_goal_completions', 4, 75),
    ('three_day_streak', 'Three Day Streak',
     'Maintain a three-weekday time-tracking streak.',
     '/static/images/achievements/fire.svg',
     'weekday_streak', 3, 20),
    ('five_day_streak', 'Full Workweek Streak',
     'Maintain a five-weekday time-tracking streak.',
     '/static/images/achievements/fire.svg',
     'weekday_streak', 5, 35),
    ('ten_day_streak', 'Ten Day Streak',
     'Maintain a ten-weekday time-tracking streak.',
     '/static/images/achievements/lightning-charge.svg',
     'weekday_streak', 10, 70),
    ('twenty_day_streak', 'Twenty Day Streak',
     'Maintain a twenty-weekday time-tracking streak.',
     '/static/images/achievements/stars.svg',
     'weekday_streak', 20, 150),
    ('legacy_pioneer', 'Legacy Pioneer',
     'A retired demonstration achievement retained for previous earners.',
     '/static/images/achievements/archive.svg',
     'completed_time_entries', 1, 5)
ON CONFLICT DO NOTHING;

-- Normalize the built-in catalogue after a rerun without changing custom
-- administrator-created achievements.
UPDATE achievement_definitions
SET trigger_type = catalogue.trigger_type,
    target_value = catalogue.target_value,
    points = catalogue.points,
    is_active = TRUE
FROM (VALUES
    ('first_project', 'owned_projects', 1::NUMERIC, 10),
    ('first_time_entry', 'completed_time_entries', 1::NUMERIC, 10),
    ('detailed_tracker', 'completed_time_entries', 10::NUMERIC, 25),
    ('clear_communicator', 'meaningful_descriptions', 1::NUMERIC, 10),
    ('description_habit', 'meaningful_descriptions', 10::NUMERIC, 25),
    ('first_hour', 'tracked_minutes', 60::NUMERIC, 10),
    ('ten_hours', 'tracked_minutes', 600::NUMERIC, 40),
    ('project_explorer', 'distinct_projects_tracked', 2::NUMERIC, 15),
    ('project_adventurer', 'distinct_projects_tracked', 5::NUMERIC, 35),
    ('getting_into_rhythm', 'distinct_tracking_days', 3::NUMERIC, 15),
    ('weekly_momentum', 'weekly_distinct_tracking_days', 5::NUMERIC, 25),
    ('fifty_entries', 'completed_time_entries', 50::NUMERIC, 50),
    ('hundred_entries', 'completed_time_entries', 100::NUMERIC, 100),
    ('first_daily_goal', 'daily_goal_completions', 1::NUMERIC, 15),
    ('ten_daily_goals', 'daily_goal_completions', 10::NUMERIC, 50),
    ('first_weekly_goal', 'weekly_goal_completions', 1::NUMERIC, 25),
    ('four_weekly_goals', 'weekly_goal_completions', 4::NUMERIC, 75),
    ('three_day_streak', 'weekday_streak', 3::NUMERIC, 20),
    ('five_day_streak', 'weekday_streak', 5::NUMERIC, 35),
    ('ten_day_streak', 'weekday_streak', 10::NUMERIC, 70),
    ('twenty_day_streak', 'weekday_streak', 20::NUMERIC, 150),
    ('legacy_pioneer', 'completed_time_entries', 1::NUMERIC, 5)
) AS catalogue(code, trigger_type, target_value, points)
WHERE achievement_definitions.code = catalogue.code;

-- Refresh built-in icons on rerun so databases created by an earlier version
-- move from external CDN URLs to the checked-in, offline-safe assets.
UPDATE achievement_definitions
SET icon_path = catalogue.icon_path
FROM (VALUES
    ('first_project', '/static/images/achievements/folder-check.svg'),
    ('first_time_entry', '/static/images/achievements/clock-history.svg'),
    ('detailed_tracker', '/static/images/achievements/calendar2-check.svg'),
    ('clear_communicator', '/static/images/achievements/chat-left-text.svg'),
    ('description_habit', '/static/images/achievements/journal-text.svg'),
    ('first_hour', '/static/images/achievements/hourglass-split.svg'),
    ('ten_hours', '/static/images/achievements/stopwatch.svg'),
    ('project_explorer', '/static/images/achievements/folder2-open.svg'),
    ('project_adventurer', '/static/images/achievements/map.svg'),
    ('getting_into_rhythm', '/static/images/achievements/calendar3.svg'),
    ('weekly_momentum', '/static/images/achievements/calendar-week.svg'),
    ('fifty_entries', '/static/images/achievements/list-check.svg'),
    ('hundred_entries', '/static/images/achievements/award.svg'),
    ('first_daily_goal', '/static/images/achievements/bullseye.svg'),
    ('ten_daily_goals', '/static/images/achievements/trophy.svg'),
    ('first_weekly_goal', '/static/images/achievements/calendar-check.svg'),
    ('four_weekly_goals', '/static/images/achievements/calendar2-heart.svg'),
    ('three_day_streak', '/static/images/achievements/fire.svg'),
    ('five_day_streak', '/static/images/achievements/fire.svg'),
    ('ten_day_streak', '/static/images/achievements/lightning-charge.svg'),
    ('twenty_day_streak', '/static/images/achievements/stars.svg'),
    ('legacy_pioneer', '/static/images/achievements/archive.svg')
) AS catalogue(code, icon_path)
WHERE achievement_definitions.code = catalogue.code;

-- One row stores a user's progress and eventual unlock for a definition.
-- Keeping the definition row and using is_active instead of deletion preserves
-- earned achievements after an administrator deactivates a rule.
CREATE TABLE IF NOT EXISTS user_achievements (
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    achievement_id BIGINT NOT NULL
        REFERENCES achievement_definitions(achievement_id) ON DELETE RESTRICT,
    project_id BIGINT REFERENCES projects(project_id) ON DELETE SET NULL,
    progress_value NUMERIC(12,2) NOT NULL DEFAULT 0,
    unlocked_at TIMESTAMPTZ,
    notification_seen_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, achievement_id),
    CONSTRAINT user_achievements_progress_nonnegative CHECK (progress_value >= 0),
    CONSTRAINT user_achievements_notification_after_unlock CHECK (
        notification_seen_at IS NULL
        OR (unlocked_at IS NOT NULL AND notification_seen_at >= unlocked_at)
    )
);
CREATE INDEX IF NOT EXISTS user_achievements_unlocked_index
    ON user_achievements (user_id, unlocked_at DESC)
    WHERE unlocked_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS user_achievements_project_index
    ON user_achievements (project_id, unlocked_at DESC)
    WHERE project_id IS NOT NULL AND unlocked_at IS NOT NULL;
DROP TRIGGER IF EXISTS user_achievements_set_updated_at ON user_achievements;
CREATE TRIGGER user_achievements_set_updated_at
BEFORE UPDATE ON user_achievements
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Enforce CMP2-13 at the database boundary: an inactive definition cannot be
-- newly unlocked, while an existing unlock remains valid and visible.
CREATE OR REPLACE FUNCTION prevent_inactive_achievement_unlock()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.unlocked_at IS NOT NULL
       AND (TG_OP = 'INSERT' OR OLD.unlocked_at IS NULL)
       AND NOT EXISTS (
           SELECT 1 FROM achievement_definitions
           WHERE achievement_id = NEW.achievement_id AND is_active
       ) THEN
        RAISE EXCEPTION 'Inactive achievements cannot be newly earned';
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS user_achievements_require_active_definition
    ON user_achievements;
CREATE TRIGGER user_achievements_require_active_definition
BEFORE INSERT OR UPDATE OF achievement_id, unlocked_at ON user_achievements
FOR EACH ROW EXECUTE FUNCTION prevent_inactive_achievement_unlock();

-- Daily and weekly goals are private per-user settings. The partial unique
-- index permits historical inactive goals but only one active goal per type.
CREATE TABLE IF NOT EXISTS user_goals (
    goal_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    goal_type VARCHAR(6) NOT NULL CHECK (goal_type IN ('daily', 'weekly')),
    target_minutes INTEGER NOT NULL CHECK (target_minutes > 0),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS user_goals_one_active_type
    ON user_goals (user_id, goal_type) WHERE is_active;
CREATE INDEX IF NOT EXISTS user_goals_user_index
    ON user_goals (user_id, created_at DESC);
DROP TRIGGER IF EXISTS user_goals_set_updated_at ON user_goals;
CREATE TRIGGER user_goals_set_updated_at
BEFORE UPDATE ON user_goals
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Demo goals exercise absent, daily-only, weekly-only, both-active, and
-- historical-deactivated states. This section intentionally affects only the
-- five documented local administrator accounts.
DELETE FROM user_goals
WHERE user_id IN (
    SELECT user_id FROM users
    WHERE username IN (
        'demo_user_1', 'demo_user_2', 'liam.chen',
        'sophie.martin', 'caleb.young'
    )
      AND LOWER(email) LIKE '%@momentum.local'
);

INSERT INTO user_goals (user_id, goal_type, target_minutes, is_active)
SELECT u.user_id, goal.goal_type, goal.target_minutes, goal.is_active
FROM users AS u
INNER JOIN (VALUES
    ('demo_user_2', 'daily'::VARCHAR, 120, TRUE),
    ('liam.chen', 'weekly'::VARCHAR, 1200, TRUE),
    ('sophie.martin', 'daily'::VARCHAR, 240, TRUE),
    ('sophie.martin', 'weekly'::VARCHAR, 1800, TRUE),
    ('caleb.young', 'daily'::VARCHAR, 180, FALSE),
    ('caleb.young', 'daily'::VARCHAR, 300, TRUE),
    ('caleb.young', 'weekly'::VARCHAR, 1500, TRUE)
) AS goal(username, goal_type, target_minutes, is_active)
  ON goal.username = u.username
WHERE LOWER(u.email) LIKE '%@momentum.local';

-- Every built-in definition receives a row for every demo administrator. The
-- account personas deliberately cover catalogue UI and notification states:
--   demo_user_1 = locked with zero progress
--   demo_user_2 = locked with partial progress
--   liam.chen    = unlocked exactly at target, notification unseen
--   sophie.martin= unlocked beyond target, notification seen
--   caleb.young  = a repeatable mixture of all four states
WITH demo_users AS (
    SELECT
        u.user_id,
        u.username,
        CASE u.username
            WHEN 'demo_user_1' THEN 1
            WHEN 'demo_user_2' THEN 2
            WHEN 'liam.chen' THEN 3
            WHEN 'sophie.martin' THEN 4
            WHEN 'caleb.young' THEN 5
        END AS persona,
        (
            SELECT MIN(pm.project_id)
            FROM project_members AS pm
            WHERE pm.user_id = u.user_id AND pm.role = 'owner'
        ) AS owned_project_id
    FROM users AS u
    WHERE u.username IN (
        'demo_user_1', 'demo_user_2', 'liam.chen',
        'sophie.martin', 'caleb.young'
    )
      AND LOWER(u.email) LIKE '%@momentum.local'
),
catalogue AS (
    SELECT
        ad.*,
        ROW_NUMBER() OVER (ORDER BY ad.achievement_id) AS catalogue_number
    FROM achievement_definitions AS ad
    WHERE ad.code IN (
        'first_project', 'first_time_entry', 'detailed_tracker',
        'clear_communicator', 'description_habit', 'first_hour',
        'ten_hours', 'project_explorer', 'project_adventurer',
        'getting_into_rhythm', 'weekly_momentum', 'fifty_entries',
        'hundred_entries', 'first_daily_goal', 'ten_daily_goals',
        'first_weekly_goal', 'four_weekly_goals', 'three_day_streak',
        'five_day_streak', 'ten_day_streak', 'twenty_day_streak',
        'legacy_pioneer'
    )
),
demo_matrix AS (
    SELECT
        du.*,
        c.achievement_id,
        c.trigger_type,
        c.target_value,
        c.catalogue_number,
        CASE
            WHEN du.persona = 1 THEN 1
            WHEN du.persona = 2 THEN 2
            WHEN du.persona = 3 THEN 3
            WHEN du.persona = 4 THEN 4
            ELSE ((c.catalogue_number - 1) % 4) + 1
        END AS state_number
    FROM demo_users AS du
    CROSS JOIN catalogue AS c
),
demo_states AS (
    SELECT
        dm.*,
        CASE state_number
            WHEN 1 THEN 0::NUMERIC
            WHEN 2 THEN CASE
                WHEN target_value <= 1 THEN 0
                ELSE GREATEST(1, FLOOR(target_value * 0.60))
            END
            WHEN 3 THEN target_value
            WHEN 4 THEN target_value + GREATEST(1, CEIL(target_value * 0.25))
        END AS seeded_progress,
        state_number IN (3, 4) AS is_unlocked
    FROM demo_matrix AS dm
)
INSERT INTO user_achievements
    (user_id, achievement_id, project_id, progress_value,
     unlocked_at, notification_seen_at)
SELECT
    user_id,
    achievement_id,
    CASE
        WHEN is_unlocked
         AND trigger_type IN (
             'owned_projects', 'completed_time_entries',
             'meaningful_descriptions', 'tracked_minutes',
             'distinct_projects_tracked', 'distinct_tracking_days',
             'weekly_distinct_tracking_days'
         )
        THEN owned_project_id
        ELSE NULL
    END,
    seeded_progress,
    CASE WHEN is_unlocked
        THEN CURRENT_TIMESTAMP - (catalogue_number + persona) * INTERVAL '1 day'
        ELSE NULL
    END,
    CASE WHEN state_number = 4
        THEN CURRENT_TIMESTAMP - (catalogue_number + persona) * INTERVAL '1 day'
             + INTERVAL '5 minutes'
        ELSE NULL
    END
FROM demo_states
ON CONFLICT (user_id, achievement_id) DO UPDATE
SET project_id = EXCLUDED.project_id,
    progress_value = EXCLUDED.progress_value,
    unlocked_at = EXCLUDED.unlocked_at,
    notification_seen_at = EXCLUDED.notification_seen_at;

-- Deactivate only after demo awards are inserted so the database guard also
-- demonstrates that historical awards survive definition deactivation.
UPDATE achievement_definitions
SET is_active = FALSE
WHERE code = 'legacy_pioneer';

COMMIT;
