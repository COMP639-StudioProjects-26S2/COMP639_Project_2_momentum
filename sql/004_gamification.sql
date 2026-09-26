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

-- Shared starter definitions use objective counts that every implementation
-- can calculate consistently. ON CONFLICT makes this safe to rerun after an
-- administrator has already created one of the definitions.
INSERT INTO achievement_definitions
    (code, name, description, icon_path, trigger_type, target_value, points)
VALUES
    ('first_project', 'First Project',
     'Create your first project and begin organising your work.',
     'https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.3/icons/folder-check.svg',
     'owned_projects', 1, 10),
    ('first_time_entry', 'First Time Entry',
     'Complete your first valid time entry.',
     'https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.3/icons/clock-history.svg',
     'completed_time_entries', 1, 10),
    ('detailed_tracker', 'Detailed Tracker',
     'Complete ten valid time entries and establish a tracking habit.',
     'https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.3/icons/calendar2-check.svg',
     'completed_time_entries', 10, 25)
ON CONFLICT DO NOTHING;

-- If one of the starter definitions was entered manually before this migration
-- was rerun, normalize its measurable rule without creating a duplicate.
UPDATE achievement_definitions
SET trigger_type = CASE code
        WHEN 'first_project' THEN 'owned_projects'
        ELSE 'completed_time_entries'
    END,
    target_value = CASE code
        WHEN 'detailed_tracker' THEN 10
        ELSE 1
    END,
    points = CASE code
        WHEN 'detailed_tracker' THEN 25
        ELSE 10
    END
WHERE code IN ('first_project', 'first_time_entry', 'detailed_tracker');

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

-- Demo-only backfill for the five known local administrator accounts. Progress
-- is calculated from actual seeded records; no non-local account is affected.
-- Reruns preserve existing unlock dates and notification state.
WITH demo_users AS (
    SELECT user_id
    FROM users
    WHERE username IN (
        'demo_user_1', 'demo_user_2', 'liam.chen',
        'sophie.martin', 'caleb.young'
    )
      AND LOWER(email) LIKE '%@momentum.local'
),
demo_progress AS (
    SELECT
        u.user_id,
        a.achievement_id,
        CASE
            WHEN a.trigger_type = 'owned_projects' THEN (
                SELECT COUNT(*)::NUMERIC
                FROM project_members AS pm
                WHERE pm.user_id = u.user_id AND pm.role = 'owner'
            )
            WHEN a.trigger_type = 'completed_time_entries' THEN (
                SELECT COUNT(*)::NUMERIC
                FROM time_entries AS te
                WHERE te.user_id = u.user_id
            )
        END AS progress_value,
        CASE
            WHEN a.code = 'first_project' THEN (
                SELECT MIN(pm.joined_at)
                FROM project_members AS pm
                WHERE pm.user_id = u.user_id AND pm.role = 'owner'
            )
            WHEN a.code = 'first_time_entry' THEN (
                SELECT te.end_timestamp FROM time_entries AS te
                WHERE te.user_id = u.user_id
                ORDER BY te.end_timestamp, te.time_entry_id LIMIT 1
            )
            WHEN a.code = 'detailed_tracker' THEN (
                SELECT te.end_timestamp FROM time_entries AS te
                WHERE te.user_id = u.user_id
                ORDER BY te.end_timestamp, te.time_entry_id OFFSET 9 LIMIT 1
            )
        END AS earned_at,
        a.target_value
    FROM demo_users AS u
    CROSS JOIN achievement_definitions AS a
    WHERE a.code IN ('first_project', 'first_time_entry', 'detailed_tracker')
      AND a.is_active
)
INSERT INTO user_achievements
    (user_id, achievement_id, progress_value, unlocked_at)
SELECT
    user_id,
    achievement_id,
    COALESCE(progress_value, 0),
    CASE WHEN COALESCE(progress_value, 0) >= target_value
         THEN earned_at ELSE NULL END
FROM demo_progress
ON CONFLICT (user_id, achievement_id) DO UPDATE
SET progress_value = EXCLUDED.progress_value,
    unlocked_at = COALESCE(user_achievements.unlocked_at, EXCLUDED.unlocked_at);

COMMIT;
