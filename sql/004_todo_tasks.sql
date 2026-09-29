-- CMP2-25: Project tasks. Run after database_schema.sql on existing databases.
-- This migration is repeatable and does not alter existing project data.

BEGIN;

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
    CONSTRAINT todo_tasks_status_valid CHECK (status IN ('pending', 'in_progress', 'completed')),
    CONSTRAINT todo_tasks_completion_state_consistent CHECK (
        (status = 'completed' AND completed_at IS NOT NULL)
        OR (status <> 'completed' AND completed_at IS NULL)
    )
);

-- `CREATE TABLE IF NOT EXISTS` does not add a new constraint to a database
-- where an earlier revision of this migration already created the table.
DO $$
BEGIN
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

-- A foreign key can prove that a user exists, but not that they are entitled
-- to see this particular project. Keep task creator and assignee identities
-- within the project's current membership list.
CREATE OR REPLACE FUNCTION enforce_todo_task_member_references()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM project_members
        WHERE project_id = NEW.project_id
          AND user_id = NEW.created_by_user_id
    ) THEN
        RAISE EXCEPTION 'A task creator must be a current project member';
    END IF;

    IF NEW.assigned_to_user_id IS NOT NULL AND NOT EXISTS (
        SELECT 1
        FROM project_members
        WHERE project_id = NEW.project_id
          AND user_id = NEW.assigned_to_user_id
    ) THEN
        RAISE EXCEPTION 'A task can only be assigned to a current project member';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS todo_tasks_require_project_members ON todo_tasks;
CREATE TRIGGER todo_tasks_require_project_members
BEFORE INSERT OR UPDATE OF project_id, created_by_user_id, assigned_to_user_id ON todo_tasks
FOR EACH ROW EXECUTE FUNCTION enforce_todo_task_member_references();

CREATE INDEX IF NOT EXISTS todo_tasks_project_open_due_index
    ON todo_tasks (project_id, due_date, task_id)
    WHERE deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS todo_tasks_assignee_open_status_due_index
    ON todo_tasks (assigned_to_user_id, status, due_date, task_id)
    WHERE deleted_at IS NULL AND assigned_to_user_id IS NOT NULL;

DROP TRIGGER IF EXISTS todo_tasks_set_updated_at ON todo_tasks;
CREATE TRIGGER todo_tasks_set_updated_at
BEFORE UPDATE ON todo_tasks
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

COMMIT;
