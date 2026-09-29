-- To-do Lists epic database foundation, PostgreSQL 14+.
-- Run after database_schema.sql and migrations 001 through 004.
--
-- This migration is safe to run more than once. It creates or extends the task
-- table, links generated work intervals to normal time entries, and stores
-- active and completed task-timing sessions. 004_gamification.sql is separate
-- and may be applied before or after this migration.
--
-- Application routes must still enforce the acting user's permissions and
-- perform pause/complete operations in one transaction.

BEGIN;

-- Existing databases created before the To-do epic do not have this table.
-- Fresh databases may already have it through database_schema.sql.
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
    CONSTRAINT todo_tasks_status_valid
        CHECK (status IN ('pending', 'in_progress', 'completed'))
);

-- Story 1 requires both Activity and Description. Earlier task-table versions
-- allowed a null description, so preserve any such draft rows with the task
-- title before enforcing the final rule.
UPDATE todo_tasks
SET description = title
WHERE description IS NULL OR btrim(description) = '';

ALTER TABLE todo_tasks
    ALTER COLUMN description SET NOT NULL;

-- Normalise any rows created by an earlier 004 before adding the final state
-- constraint. A completed task must have a completion timestamp; every other
-- task must not have one.
UPDATE todo_tasks
SET completed_at = COALESCE(completed_at, updated_at, created_at, CURRENT_TIMESTAMP)
WHERE status = 'completed' AND completed_at IS NULL;

UPDATE todo_tasks
SET completed_at = NULL
WHERE status <> 'completed' AND completed_at IS NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = 'todo_tasks'::regclass
          AND conname = 'todo_tasks_description_not_blank'
    ) THEN
        ALTER TABLE todo_tasks
            ADD CONSTRAINT todo_tasks_description_not_blank
            CHECK (btrim(description) <> '');
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = 'todo_tasks'::regclass
          AND conname = 'todo_tasks_completion_state_consistent'
    ) THEN
        ALTER TABLE todo_tasks
            ADD CONSTRAINT todo_tasks_completion_state_consistent CHECK (
                (status = 'completed' AND completed_at IS NOT NULL)
                OR (status <> 'completed' AND completed_at IS NULL)
            );
    END IF;
END;
$$;

CREATE INDEX IF NOT EXISTS todo_tasks_project_status_due_index
    ON todo_tasks (project_id, status, due_date, task_id)
    WHERE deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS todo_tasks_assignee_status_due_index
    ON todo_tasks (assigned_to_user_id, status, due_date, task_id)
    WHERE deleted_at IS NULL AND assigned_to_user_id IS NOT NULL;

DROP TRIGGER IF EXISTS todo_tasks_set_updated_at ON todo_tasks;
CREATE TRIGGER todo_tasks_set_updated_at
BEFORE UPDATE ON todo_tasks
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- A task creator must be an Owner or Collaborator when the task is created.
-- An assignee must also be a current Owner or Collaborator; Viewers cannot be
-- assigned work. Existing historical tasks remain valid if their creator later
-- leaves the project because creator membership is not rechecked on unrelated
-- updates.
CREATE OR REPLACE FUNCTION enforce_todo_task_member_references()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT'
       OR NEW.project_id IS DISTINCT FROM OLD.project_id
       OR NEW.created_by_user_id IS DISTINCT FROM OLD.created_by_user_id THEN
        IF NOT EXISTS (
            SELECT 1
            FROM project_members
            WHERE project_id = NEW.project_id
              AND user_id = NEW.created_by_user_id
              AND role IN ('owner', 'collaborator')
        ) THEN
            RAISE EXCEPTION
                'A task creator must be a current project Owner or Collaborator';
        END IF;
    END IF;

    IF NEW.assigned_to_user_id IS NOT NULL
       AND (
           TG_OP = 'INSERT'
           OR NEW.project_id IS DISTINCT FROM OLD.project_id
           OR NEW.assigned_to_user_id IS DISTINCT FROM OLD.assigned_to_user_id
       )
       AND NOT EXISTS (
           SELECT 1
           FROM project_members
           WHERE project_id = NEW.project_id
             AND user_id = NEW.assigned_to_user_id
             AND role IN ('owner', 'collaborator')
       ) THEN
        RAISE EXCEPTION
            'A task can only be assigned to a current project Owner or Collaborator';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS todo_tasks_require_project_members ON todo_tasks;
CREATE TRIGGER todo_tasks_require_project_members
BEFORE INSERT OR UPDATE ON todo_tasks
FOR EACH ROW EXECUTE FUNCTION enforce_todo_task_member_references();

-- Enforce the Premium/Trial entitlement at the data boundary as well as in
-- Flask. A Free user may still soft-delete an existing task, but cannot create
-- a task or change its actionable fields after the creator's entitlement ends.
CREATE OR REPLACE FUNCTION enforce_todo_task_subscription()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE creator_tier TEXT;
        actionable_change BOOLEAN;
BEGIN
    creator_tier := subscription_tier_at(NEW.created_by_user_id);

    IF TG_OP = 'INSERT' THEN
        IF creator_tier NOT IN ('trial', 'premium') THEN
            RAISE EXCEPTION 'An active Trial or Premium subscription is required';
        END IF;
        RETURN NEW;
    END IF;

    actionable_change :=
        NEW.project_id IS DISTINCT FROM OLD.project_id
        OR NEW.created_by_user_id IS DISTINCT FROM OLD.created_by_user_id
        -- Clearing an invalid assignment is allowed after downgrade; assigning
        -- or reassigning work remains a Premium/Trial action.
        OR (
            NEW.assigned_to_user_id IS DISTINCT FROM OLD.assigned_to_user_id
            AND NEW.assigned_to_user_id IS NOT NULL
        )
        OR NEW.title IS DISTINCT FROM OLD.title
        OR NEW.description IS DISTINCT FROM OLD.description
        OR NEW.due_date IS DISTINCT FROM OLD.due_date
        OR NEW.status IS DISTINCT FROM OLD.status
        OR NEW.completed_at IS DISTINCT FROM OLD.completed_at;

    IF actionable_change AND creator_tier NOT IN ('trial', 'premium') THEN
        RAISE EXCEPTION
            'This task is locked because its creator has no active Trial or Premium subscription';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS todo_tasks_require_subscription ON todo_tasks;
CREATE TRIGGER todo_tasks_require_subscription
BEFORE INSERT OR UPDATE ON todo_tasks
FOR EACH ROW EXECUTE FUNCTION enforce_todo_task_subscription();

-- Completed work remains a normal time entry. The nullable task reference
-- keeps manually entered Project 1 records unchanged and keeps standard CSV
-- exports based on time_entries only.
ALTER TABLE time_entries
    ADD COLUMN IF NOT EXISTS todo_task_id BIGINT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = 'time_entries'::regclass
          AND conname = 'time_entries_todo_task_id_fkey'
    ) THEN
        ALTER TABLE time_entries
            ADD CONSTRAINT time_entries_todo_task_id_fkey
            FOREIGN KEY (todo_task_id)
            REFERENCES todo_tasks(task_id)
            ON DELETE SET NULL;
    END IF;
END;
$$;

CREATE INDEX IF NOT EXISTS time_entries_todo_task_start_index
    ON time_entries (todo_task_id, start_timestamp DESC)
    WHERE todo_task_id IS NOT NULL;

-- Prevent a generated time entry from being attached to a task in another
-- project. Historical entries may remain linked to a soft-deleted task.
CREATE OR REPLACE FUNCTION enforce_time_entry_task_project()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE task_project_id BIGINT;
BEGIN
    IF NEW.todo_task_id IS NULL THEN
        RETURN NEW;
    END IF;

    SELECT project_id
    INTO task_project_id
    FROM todo_tasks
    WHERE task_id = NEW.todo_task_id;

    IF task_project_id IS NULL THEN
        RAISE EXCEPTION 'Referenced to-do task does not exist';
    END IF;

    IF NEW.project_id <> task_project_id THEN
        RAISE EXCEPTION
            'A task-generated time entry must use the task project';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS time_entries_require_matching_task_project ON time_entries;
CREATE TRIGGER time_entries_require_matching_task_project
BEFORE INSERT OR UPDATE ON time_entries
FOR EACH ROW EXECUTE FUNCTION enforce_time_entry_task_project();

-- One row represents one started interval. An open row has no ended_at and no
-- generated time entry. Pausing or completing closes the row and links the
-- time entry created in the same application transaction.
CREATE TABLE IF NOT EXISTS todo_task_sessions (
    session_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    task_id BIGINT NOT NULL
        REFERENCES todo_tasks(task_id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL
        REFERENCES users(user_id) ON DELETE RESTRICT,
    started_at TIMESTAMPTZ NOT NULL,
    ended_at TIMESTAMPTZ,
    time_entry_id BIGINT UNIQUE
        REFERENCES time_entries(time_entry_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT todo_task_sessions_end_after_start CHECK (
        ended_at IS NULL OR ended_at > started_at
    ),
    CONSTRAINT todo_task_sessions_open_state_consistent CHECK (
        ended_at IS NOT NULL OR time_entry_id IS NULL
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS todo_task_sessions_one_open_per_task
    ON todo_task_sessions (task_id)
    WHERE ended_at IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS todo_task_sessions_one_open_per_user
    ON todo_task_sessions (user_id)
    WHERE ended_at IS NULL;

CREATE INDEX IF NOT EXISTS todo_task_sessions_task_started_index
    ON todo_task_sessions (task_id, started_at DESC);

CREATE INDEX IF NOT EXISTS todo_task_sessions_user_started_index
    ON todo_task_sessions (user_id, started_at DESC);

DROP TRIGGER IF EXISTS todo_task_sessions_set_updated_at ON todo_task_sessions;
CREATE TRIGGER todo_task_sessions_set_updated_at
BEFORE UPDATE ON todo_task_sessions
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Starting or moving a session requires an actionable task, an active project,
-- an entitled task creator, and an Owner/Collaborator performing the work.
-- Closing an already-open session does not re-run this check, which allows the
-- application to cleanly finish or discard a session after a later role change.
CREATE OR REPLACE FUNCTION enforce_todo_task_session_start()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE task_project_id BIGINT;
        task_creator_id BIGINT;
        task_status VARCHAR(20);
        task_deleted_at TIMESTAMPTZ;
        project_archived_at TIMESTAMPTZ;
BEGIN
    IF TG_OP = 'UPDATE'
       AND NEW.task_id IS NOT DISTINCT FROM OLD.task_id
       AND NEW.user_id IS NOT DISTINCT FROM OLD.user_id
       AND NEW.started_at IS NOT DISTINCT FROM OLD.started_at THEN
        RETURN NEW;
    END IF;

    SELECT t.project_id, t.created_by_user_id, t.status, t.deleted_at,
           p.archived_at
    INTO task_project_id, task_creator_id, task_status, task_deleted_at,
         project_archived_at
    FROM todo_tasks AS t
    JOIN projects AS p ON p.project_id = t.project_id
    WHERE t.task_id = NEW.task_id
    FOR UPDATE OF t;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'To-do task does not exist';
    END IF;
    IF task_deleted_at IS NOT NULL THEN
        RAISE EXCEPTION 'Cannot start a deleted task';
    END IF;
    IF task_status = 'completed' THEN
        RAISE EXCEPTION 'Cannot start a completed task';
    END IF;
    IF project_archived_at IS NOT NULL THEN
        RAISE EXCEPTION 'Cannot start a task in an archived project';
    END IF;
    IF subscription_tier_at(task_creator_id) NOT IN ('trial', 'premium') THEN
        RAISE EXCEPTION
            'This task is locked because its creator has no active Trial or Premium subscription';
    END IF;
    IF NOT EXISTS (
        SELECT 1
        FROM project_members
        WHERE project_id = task_project_id
          AND user_id = NEW.user_id
          AND role IN ('owner', 'collaborator')
    ) THEN
        RAISE EXCEPTION
            'Only a current project Owner or Collaborator can track this task';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS todo_task_sessions_validate_start ON todo_task_sessions;
CREATE TRIGGER todo_task_sessions_validate_start
BEFORE INSERT OR UPDATE ON todo_task_sessions
FOR EACH ROW EXECUTE FUNCTION enforce_todo_task_session_start();

-- If a session links to a generated entry, both records must describe the same
-- task, user, and exact interval. A closed session may have no link only when a
-- previously generated entry was later deleted and ON DELETE SET NULL applied.
CREATE OR REPLACE FUNCTION enforce_todo_session_time_entry_match()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE linked_entry time_entries%ROWTYPE;
BEGIN
    IF NEW.time_entry_id IS NULL THEN
        RETURN NEW;
    END IF;

    IF NEW.ended_at IS NULL THEN
        RAISE EXCEPTION 'An open task session cannot have a time entry';
    END IF;

    SELECT *
    INTO linked_entry
    FROM time_entries
    WHERE time_entry_id = NEW.time_entry_id;

    IF NOT FOUND
       OR linked_entry.todo_task_id IS DISTINCT FROM NEW.task_id
       OR linked_entry.user_id IS DISTINCT FROM NEW.user_id
       OR linked_entry.start_timestamp IS DISTINCT FROM NEW.started_at
       OR linked_entry.end_timestamp IS DISTINCT FROM NEW.ended_at THEN
        RAISE EXCEPTION
            'Task session and generated time entry must use the same task, user, and interval';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS todo_task_sessions_match_time_entry ON todo_task_sessions;
CREATE TRIGGER todo_task_sessions_match_time_entry
BEFORE INSERT OR UPDATE ON todo_task_sessions
FOR EACH ROW EXECUTE FUNCTION enforce_todo_session_time_entry_match();

-- A task cannot be marked Completed while a timer is open, and timed
-- completion requires at least one generated time entry. The constraint is
-- deferred so the route can close the session, insert its time entry, and mark
-- the task complete in any order within one transaction.
CREATE OR REPLACE FUNCTION enforce_completed_todo_task_has_time_entry()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status = 'completed'
       AND (
           TG_OP = 'INSERT'
           OR OLD.status IS DISTINCT FROM NEW.status
       ) THEN
        IF EXISTS (
            SELECT 1
            FROM todo_task_sessions
            WHERE task_id = NEW.task_id AND ended_at IS NULL
        ) THEN
            RAISE EXCEPTION 'A completed task cannot have an open session';
        END IF;

        IF NOT EXISTS (
            SELECT 1
            FROM time_entries
            WHERE todo_task_id = NEW.task_id
        ) THEN
            RAISE EXCEPTION
                'A timed task requires at least one time entry before completion';
        END IF;
    END IF;

    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS todo_tasks_validate_completed_state ON todo_tasks;
CREATE CONSTRAINT TRIGGER todo_tasks_validate_completed_state
AFTER INSERT OR UPDATE ON todo_tasks
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION enforce_completed_todo_task_has_time_entry();

-- Clear an assignment when the assignee leaves the project, moves to another
-- membership record, or becomes a Viewer. The task and its history remain.
CREATE OR REPLACE FUNCTION clear_invalid_todo_task_assignment()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE'
       OR NEW.project_id IS DISTINCT FROM OLD.project_id
       OR NEW.user_id IS DISTINCT FROM OLD.user_id
       OR NEW.role = 'viewer' THEN
        UPDATE todo_tasks
        SET assigned_to_user_id = NULL
        WHERE project_id = OLD.project_id
          AND assigned_to_user_id = OLD.user_id;
    END IF;

    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS project_members_clear_task_assignment_delete
    ON project_members;
CREATE TRIGGER project_members_clear_task_assignment_delete
AFTER DELETE ON project_members
FOR EACH ROW EXECUTE FUNCTION clear_invalid_todo_task_assignment();

DROP TRIGGER IF EXISTS project_members_clear_task_assignment_update
    ON project_members;
CREATE TRIGGER project_members_clear_task_assignment_update
AFTER UPDATE ON project_members
FOR EACH ROW EXECUTE FUNCTION clear_invalid_todo_task_assignment();

-- Soft-deleting a task discards only an unfinished open interval. Closed
-- sessions and generated time entries are historical records and remain.
CREATE OR REPLACE FUNCTION discard_open_session_for_deleted_task()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL THEN
        DELETE FROM todo_task_sessions
        WHERE task_id = NEW.task_id AND ended_at IS NULL;
    END IF;

    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS todo_tasks_discard_open_session_on_delete ON todo_tasks;
CREATE TRIGGER todo_tasks_discard_open_session_on_delete
AFTER UPDATE OF deleted_at ON todo_tasks
FOR EACH ROW EXECUTE FUNCTION discard_open_session_for_deleted_task();

COMMIT;
