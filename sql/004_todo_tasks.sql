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
    CONSTRAINT todo_tasks_status_valid CHECK (status IN ('pending', 'in_progress', 'completed'))
);

CREATE INDEX IF NOT EXISTS todo_tasks_project_open_due_index
    ON todo_tasks (project_id, due_date, task_id)
    WHERE deleted_at IS NULL;

DROP TRIGGER IF EXISTS todo_tasks_set_updated_at ON todo_tasks;
CREATE TRIGGER todo_tasks_set_updated_at
BEFORE UPDATE ON todo_tasks
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

COMMIT;
