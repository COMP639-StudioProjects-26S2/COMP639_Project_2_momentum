-- Momentum database schema for PostgreSQL 14+.
-- Run once against a new local development database. Structure only.

BEGIN;

DO $$
BEGIN
    CREATE TYPE project_role AS ENUM ('owner', 'collaborator', 'viewer');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS users (
    user_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username VARCHAR(50) NOT NULL,
    email VARCHAR(254) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    first_name VARCHAR(100),
    last_name VARCHAR(100),
    description TEXT,
    profile_image_path VARCHAR(500),
    timezone VARCHAR(64) NOT NULL DEFAULT 'Pacific/Auckland',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT users_username_not_blank CHECK (btrim(username) <> ''),
    CONSTRAINT users_email_not_blank CHECK (btrim(email) <> '')
);

-- Supports a local database where the earlier users-only migration was run.
ALTER TABLE users ADD COLUMN IF NOT EXISTS description TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS profile_image_path VARCHAR(500);
ALTER TABLE users ADD COLUMN IF NOT EXISTS timezone VARCHAR(64) NOT NULL DEFAULT 'Pacific/Auckland';
ALTER TABLE users ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP;
CREATE UNIQUE INDEX IF NOT EXISTS users_username_ci_unique ON users (LOWER(username));
CREATE UNIQUE INDEX IF NOT EXISTS users_email_ci_unique ON users (LOWER(email));

CREATE TABLE IF NOT EXISTS projects (
    project_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name VARCHAR(150) NOT NULL,
    description TEXT,
    cover_image_path VARCHAR(500),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT projects_name_not_blank CHECK (btrim(name) <> '')
);

CREATE TABLE IF NOT EXISTS project_members (
    project_id BIGINT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    role project_role NOT NULL,
    joined_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (project_id, user_id)
);

-- CMP2-50 is self-referential, so add it after the projects table exists.
ALTER TABLE projects ADD COLUMN IF NOT EXISTS parent_project_id BIGINT
    REFERENCES projects(project_id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS projects_parent_project_id_index
    ON projects (parent_project_id);

-- Return a hierarchy label without disclosing ancestors the actor cannot access.
CREATE OR REPLACE FUNCTION accessible_project_path(
    target_project_id BIGINT,
    actor_user_id BIGINT
) RETURNS TEXT
LANGUAGE sql
STABLE
AS $$
    WITH RECURSIVE ancestors AS (
        SELECT p.project_id, p.name, p.parent_project_id, 0 AS distance
        FROM projects AS p
        WHERE p.project_id = target_project_id
        UNION ALL
        SELECT p.project_id, p.name, p.parent_project_id, a.distance + 1
        FROM projects AS p
        INNER JOIN ancestors AS a ON p.project_id = a.parent_project_id
    )
    SELECT string_agg(a.name, ' / ' ORDER BY a.distance DESC)
    FROM ancestors AS a
    WHERE EXISTS (
        SELECT 1 FROM project_members AS pm
        WHERE pm.project_id = a.project_id AND pm.user_id = actor_user_id
    );
$$;
CREATE UNIQUE INDEX IF NOT EXISTS project_members_one_owner ON project_members (project_id) WHERE role = 'owner';
CREATE INDEX IF NOT EXISTS project_members_user_id_index ON project_members (user_id);

CREATE TABLE IF NOT EXISTS project_member_grants (
    source_project_id BIGINT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    project_id BIGINT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    role project_role NOT NULL,
    share_subprojects BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (source_project_id, project_id, user_id),
    CONSTRAINT project_member_grants_share_only_at_source CHECK (
        NOT share_subprojects OR source_project_id = project_id
    ),
    CONSTRAINT project_member_grants_non_owner CHECK (role <> 'owner')
);
CREATE INDEX IF NOT EXISTS project_member_grants_effective_index
    ON project_member_grants (project_id, user_id);

CREATE TABLE IF NOT EXISTS project_member_opt_outs (
    project_id BIGINT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (project_id, user_id)
);

CREATE OR REPLACE FUNCTION prevent_opted_out_project_grant()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM project_member_opt_outs
        WHERE project_id = NEW.project_id AND user_id = NEW.user_id
    ) THEN
        RETURN NULL;
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS project_member_grants_respect_opt_out ON project_member_grants;
CREATE TRIGGER project_member_grants_respect_opt_out
BEFORE INSERT OR UPDATE ON project_member_grants
FOR EACH ROW EXECUTE FUNCTION prevent_opted_out_project_grant();

CREATE TABLE IF NOT EXISTS time_entries (
    time_entry_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    project_id BIGINT NOT NULL REFERENCES projects(project_id) ON DELETE RESTRICT,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    start_timestamp TIMESTAMPTZ NOT NULL,
    end_timestamp TIMESTAMPTZ NOT NULL,
    activity VARCHAR(150) NOT NULL,
    description TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT time_entries_end_after_start CHECK (end_timestamp > start_timestamp),
    CONSTRAINT time_entries_activity_not_blank CHECK (btrim(activity) <> '')
);
CREATE INDEX IF NOT EXISTS time_entries_project_start_index ON time_entries (project_id, start_timestamp DESC);
CREATE INDEX IF NOT EXISTS time_entries_user_start_index ON time_entries (user_id, start_timestamp DESC);

-- Label tables are part of the base structure. Subscription-backed mutation
-- triggers are installed by sql/011_time_entry_labels.sql after migration 003.
CREATE TABLE IF NOT EXISTS labels (
    label_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    name VARCHAR(80) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT labels_name_not_blank CHECK (btrim(name) <> '')
);
CREATE UNIQUE INDEX IF NOT EXISTS labels_user_name_ci_unique
    ON labels (user_id, LOWER(btrim(name)));
CREATE INDEX IF NOT EXISTS labels_user_name_index
    ON labels (user_id, LOWER(name), label_id);

CREATE TABLE IF NOT EXISTS time_entry_labels (
    time_entry_id BIGINT NOT NULL
        REFERENCES time_entries(time_entry_id) ON DELETE CASCADE,
    label_id BIGINT NOT NULL
        REFERENCES labels(label_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (time_entry_id, label_id)
);
CREATE INDEX IF NOT EXISTS time_entry_labels_label_entry_index
    ON time_entry_labels (label_id, time_entry_id);

CREATE TABLE IF NOT EXISTS todo_tasks (
    task_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    project_id BIGINT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    created_by_user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    assigned_to_user_id BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    title VARCHAR(150) NOT NULL,
    description TEXT,
    due_date DATE,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    completed_at TIMESTAMPTZ,
    deleted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT todo_tasks_title_not_blank CHECK (btrim(title) <> ''),
    CONSTRAINT todo_tasks_status_valid CHECK (status IN ('pending', 'in_progress', 'completed'))
);
CREATE INDEX IF NOT EXISTS todo_tasks_project_open_due_index
    ON todo_tasks (project_id, due_date, task_id)
    WHERE deleted_at IS NULL;

-- PythonAnywhere database users cannot install the btree_gist extension, so
-- enforce SCRUM-50 with a portable trigger instead. Locking the user's row
-- serialises concurrent inserts for that user; entries may touch at an end
-- point, but their time ranges must not overlap.
ALTER TABLE time_entries DROP CONSTRAINT IF EXISTS time_entries_no_user_overlap;
CREATE OR REPLACE FUNCTION prevent_overlapping_time_entries()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    PERFORM 1 FROM users WHERE user_id = NEW.user_id FOR UPDATE;

    IF EXISTS (
        SELECT 1
        FROM time_entries AS existing_entry
        WHERE existing_entry.user_id = NEW.user_id
          AND existing_entry.time_entry_id <> COALESCE(NEW.time_entry_id, -1)
          AND existing_entry.start_timestamp < NEW.end_timestamp
          AND existing_entry.end_timestamp > NEW.start_timestamp
    ) THEN
        RAISE EXCEPTION 'time entry overlaps an existing entry for this user';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS time_entries_prevent_overlap ON time_entries;
CREATE TRIGGER time_entries_prevent_overlap
BEFORE INSERT OR UPDATE OF user_id, start_timestamp, end_timestamp ON time_entries
FOR EACH ROW EXECUTE FUNCTION prevent_overlapping_time_entries();

CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS users_set_updated_at ON users;
CREATE TRIGGER users_set_updated_at BEFORE UPDATE ON users FOR EACH ROW EXECUTE FUNCTION set_updated_at();
DROP TRIGGER IF EXISTS projects_set_updated_at ON projects;
CREATE TRIGGER projects_set_updated_at BEFORE UPDATE ON projects FOR EACH ROW EXECUTE FUNCTION set_updated_at();
DROP TRIGGER IF EXISTS time_entries_set_updated_at ON time_entries;
CREATE TRIGGER time_entries_set_updated_at BEFORE UPDATE ON time_entries FOR EACH ROW EXECUTE FUNCTION set_updated_at();
DROP TRIGGER IF EXISTS todo_tasks_set_updated_at ON todo_tasks;
CREATE TRIGGER todo_tasks_set_updated_at BEFORE UPDATE ON todo_tasks FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Checked at commit so a project and its owner membership can be added together.
CREATE OR REPLACE FUNCTION enforce_exactly_one_project_owner()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE affected_project_id BIGINT; owner_count INTEGER;
BEGIN
    affected_project_id = COALESCE(NEW.project_id, OLD.project_id);
    IF EXISTS (SELECT 1 FROM projects WHERE project_id = affected_project_id) THEN
        SELECT COUNT(*) INTO owner_count FROM project_members
        WHERE project_id = affected_project_id AND role = 'owner';
        IF owner_count <> 1 THEN
            RAISE EXCEPTION 'Project % must have exactly one owner', affected_project_id;
        END IF;
    END IF;
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS projects_require_owner ON projects;
CREATE CONSTRAINT TRIGGER projects_require_owner AFTER INSERT OR UPDATE ON projects
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION enforce_exactly_one_project_owner();
DROP TRIGGER IF EXISTS project_members_require_owner ON project_members;
CREATE CONSTRAINT TRIGGER project_members_require_owner AFTER INSERT OR UPDATE OR DELETE ON project_members
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION enforce_exactly_one_project_owner();

COMMIT;
