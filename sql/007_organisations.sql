-- Organisations epic database foundation, PostgreSQL 14+.
-- Run after database_schema.sql and migrations 001 through 006.
--
-- The Jira epic uses "Organisations" for two classification features: nested
-- project hierarchies and user-owned labels. No separate organisations entity
-- is required by its stories. This repeatable migration stores the hierarchy,
-- derives inherited access without copying memberships into every child, and
-- adds labels for normal time entries.

BEGIN;

-- CMP2-50/CMP2-51: a nullable self-reference makes existing projects top-level
-- and keeps every historical time entry linked to its original project.
ALTER TABLE projects
    ADD COLUMN IF NOT EXISTS parent_project_id BIGINT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = 'projects'::regclass
          AND conname = 'projects_parent_project_id_fkey'
    ) THEN
        ALTER TABLE projects
            ADD CONSTRAINT projects_parent_project_id_fkey
            FOREIGN KEY (parent_project_id)
            REFERENCES projects(project_id)
            ON DELETE RESTRICT;
    END IF;
END;
$$;

CREATE INDEX IF NOT EXISTS projects_parent_project_index
    ON projects (parent_project_id, project_id)
    WHERE parent_project_id IS NOT NULL;

-- Reject self-parenting, cycles, and any move that would place the project or
-- one of its existing descendants below level four.
CREATE OR REPLACE FUNCTION enforce_project_hierarchy()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE ancestor_count INTEGER := 0;
        descendant_depth INTEGER := 0;
        creates_cycle BOOLEAN := FALSE;
BEGIN
    IF NEW.parent_project_id IS NULL THEN
        RETURN NEW;
    END IF;

    IF NEW.parent_project_id = NEW.project_id THEN
        RAISE EXCEPTION 'A project cannot be its own parent';
    END IF;

    -- Serialize competing changes around the chosen parent.
    PERFORM 1
    FROM projects
    WHERE project_id = NEW.parent_project_id
    FOR UPDATE;

    WITH RECURSIVE ancestor_chain AS (
        SELECT p.project_id,
               p.parent_project_id,
               1 AS distance,
               ARRAY[p.project_id]::BIGINT[] AS visited
        FROM projects AS p
        WHERE p.project_id = NEW.parent_project_id

        UNION ALL

        SELECT parent.project_id,
               parent.parent_project_id,
               chain.distance + 1,
               chain.visited || parent.project_id
        FROM ancestor_chain AS chain
        JOIN projects AS parent
          ON parent.project_id = chain.parent_project_id
        WHERE NOT parent.project_id = ANY(chain.visited)
    )
    SELECT COALESCE(MAX(distance), 0),
           COALESCE(BOOL_OR(project_id = NEW.project_id), FALSE)
    INTO ancestor_count, creates_cycle
    FROM ancestor_chain;

    IF creates_cycle THEN
        RAISE EXCEPTION 'Moving this project would create a circular hierarchy';
    END IF;

    IF TG_OP = 'UPDATE' THEN
        WITH RECURSIVE descendants AS (
            SELECT p.project_id, 0 AS distance
            FROM projects AS p
            WHERE p.project_id = NEW.project_id

            UNION ALL

            SELECT child.project_id, descendants.distance + 1
            FROM descendants
            JOIN projects AS child
              ON child.parent_project_id = descendants.project_id
        )
        SELECT COALESCE(MAX(distance), 0)
        INTO descendant_depth
        FROM descendants;
    END IF;

    IF ancestor_count + 1 + descendant_depth > 4 THEN
        RAISE EXCEPTION 'Project hierarchies may contain at most four levels';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS projects_validate_hierarchy ON projects;
CREATE TRIGGER projects_validate_hierarchy
BEFORE INSERT OR UPDATE OF parent_project_id ON projects
FOR EACH ROW EXECUTE FUNCTION enforce_project_hierarchy();

-- CMP2-52: direct membership stays as one row. include_subprojects means that
-- role is inherited by accessible descendants; no child membership rows are
-- copied, so removing inherited access never removes a separate direct role.
ALTER TABLE project_members
    ADD COLUMN IF NOT EXISTS include_subprojects BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE project_member_invitations
    ADD COLUMN IF NOT EXISTS include_subprojects BOOLEAN NOT NULL DEFAULT FALSE;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = 'project_members'::regclass
          AND conname = 'project_members_owner_not_inherited'
    ) THEN
        ALTER TABLE project_members
            ADD CONSTRAINT project_members_owner_not_inherited
            CHECK (role <> 'owner' OR NOT include_subprojects);
    END IF;
END;
$$;

-- Return the strongest current role supplied directly on a project or inherited
-- from an ancestor that was explicitly shared with its sub-projects.
CREATE OR REPLACE FUNCTION effective_project_role(
    p_project_id BIGINT,
    p_user_id BIGINT
)
RETURNS project_role LANGUAGE sql STABLE AS $$
    WITH RECURSIVE lineage AS (
        SELECT p.project_id, p.parent_project_id, 0 AS distance
        FROM projects AS p
        WHERE p.project_id = p_project_id

        UNION ALL

        SELECT parent.project_id,
               parent.parent_project_id,
               lineage.distance + 1
        FROM lineage
        JOIN projects AS parent
          ON parent.project_id = lineage.parent_project_id
    ), applicable_roles AS (
        SELECT pm.role
        FROM lineage
        JOIN project_members AS pm
          ON pm.project_id = lineage.project_id
        WHERE pm.user_id = p_user_id
          AND (lineage.distance = 0 OR pm.include_subprojects)
    )
    SELECT CASE
        WHEN BOOL_OR(role = 'owner') THEN 'owner'::project_role
        WHEN BOOL_OR(role = 'collaborator') THEN 'collaborator'::project_role
        WHEN BOOL_OR(role = 'viewer') THEN 'viewer'::project_role
        ELSE NULL::project_role
    END
    FROM applicable_roles;
$$;

-- Build only the contiguous part of a path that the user can access. Recursion
-- stops at the first inaccessible parent so confidential ancestor names cannot
-- leak into pages, reports, or exports.
CREATE OR REPLACE FUNCTION accessible_project_path(
    p_project_id BIGINT,
    p_user_id BIGINT
)
RETURNS TEXT LANGUAGE sql STABLE AS $$
    WITH RECURSIVE accessible_lineage AS (
        SELECT p.project_id,
               p.parent_project_id,
               p.name,
               0 AS distance
        FROM projects AS p
        WHERE p.project_id = p_project_id
          AND effective_project_role(p.project_id, p_user_id) IS NOT NULL

        UNION ALL

        SELECT parent.project_id,
               parent.parent_project_id,
               parent.name,
               lineage.distance + 1
        FROM accessible_lineage AS lineage
        JOIN projects AS parent
          ON parent.project_id = lineage.parent_project_id
        WHERE effective_project_role(parent.project_id, p_user_id) IS NOT NULL
    )
    SELECT STRING_AGG(name, ' > ' ORDER BY distance DESC)
    FROM accessible_lineage;
$$;

-- Report routes can expand a selected parent and receive only descendants the
-- requesting user may access. Passing FALSE excludes the selected parent.
CREATE OR REPLACE FUNCTION accessible_project_descendants(
    p_project_id BIGINT,
    p_user_id BIGINT,
    p_include_root BOOLEAN DEFAULT TRUE
)
RETURNS TABLE(project_id BIGINT) LANGUAGE sql STABLE AS $$
    WITH RECURSIVE descendants AS (
        SELECT p.project_id, 0 AS distance
        FROM projects AS p
        WHERE p.project_id = p_project_id

        UNION ALL

        SELECT child.project_id, descendants.distance + 1
        FROM descendants
        JOIN projects AS child
          ON child.parent_project_id = descendants.project_id
    )
    SELECT descendants.project_id
    FROM descendants
    WHERE (p_include_root OR descendants.distance > 0)
      AND effective_project_role(descendants.project_id, p_user_id) IS NOT NULL;
$$;

-- Enabling descendant sharing is a paid action owned by the selected project's
-- direct Owner. Disabling it remains possible after expiry so access can always
-- be revoked safely.
CREATE OR REPLACE FUNCTION enforce_subproject_share_subscription()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE owner_id BIGINT;
BEGIN
    IF NEW.include_subprojects
       AND (
           TG_OP = 'INSERT'
           OR NEW.include_subprojects IS DISTINCT FROM OLD.include_subprojects
           OR NEW.project_id IS DISTINCT FROM OLD.project_id
       ) THEN
        SELECT user_id
        INTO owner_id
        FROM project_members
        WHERE project_id = NEW.project_id AND role = 'owner';

        IF owner_id IS NULL
           OR subscription_tier_at(owner_id) NOT IN ('trial', 'premium') THEN
            RAISE EXCEPTION
                'An active Trial or Premium subscription is required to share sub-projects';
        END IF;
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS project_members_validate_subproject_share
    ON project_members;
CREATE TRIGGER project_members_validate_subproject_share
BEFORE INSERT OR UPDATE OF project_id, include_subprojects ON project_members
FOR EACH ROW EXECUTE FUNCTION enforce_subproject_share_subscription();

DROP TRIGGER IF EXISTS project_invitations_validate_subproject_share
    ON project_member_invitations;
CREATE TRIGGER project_invitations_validate_subproject_share
BEFORE INSERT OR UPDATE OF project_id, include_subprojects
ON project_member_invitations
FOR EACH ROW EXECUTE FUNCTION enforce_subproject_share_subscription();

-- Existing export limits remain unchanged, but inherited Owner/Collaborator
-- access is now valid. Report routes expand descendants before calling this.
CREATE OR REPLACE FUNCTION assert_export_allowed(
    p_user_id BIGINT,
    p_project_ids BIGINT[],
    p_start_date DATE,
    p_end_date DATE
)
RETURNS VOID LANGUAGE plpgsql STABLE AS $$
DECLARE project_count INTEGER;
BEGIN
    IF p_start_date IS NULL OR p_end_date IS NULL OR p_end_date < p_start_date THEN
        RAISE EXCEPTION 'Select a valid export date range';
    END IF;

    SELECT COUNT(DISTINCT project_id)
    INTO project_count
    FROM UNNEST(p_project_ids) AS selected(project_id);

    IF project_count = 0 THEN
        RAISE EXCEPTION 'Select at least one project to export';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM UNNEST(p_project_ids) AS selected(project_id)
        WHERE effective_project_role(selected.project_id, p_user_id)
              NOT IN ('owner', 'collaborator')
           OR effective_project_role(selected.project_id, p_user_id) IS NULL
    ) THEN
        RAISE EXCEPTION 'Export includes a project the user cannot export';
    END IF;

    IF subscription_tier_at(p_user_id) = 'free'
       AND (project_count <> 1 OR p_end_date - p_start_date + 1 > 31) THEN
        RAISE EXCEPTION 'Free accounts may export one project and at most 31 days';
    END IF;
END;
$$;

-- Keep the To-do epic consistent when access is inherited. These replace the
-- direct-membership checks installed by 005 without changing task/session data.
CREATE OR REPLACE FUNCTION enforce_todo_task_member_references()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT'
       OR NEW.project_id IS DISTINCT FROM OLD.project_id
       OR NEW.created_by_user_id IS DISTINCT FROM OLD.created_by_user_id THEN
        IF effective_project_role(NEW.project_id, NEW.created_by_user_id)
           NOT IN ('owner', 'collaborator')
           OR effective_project_role(NEW.project_id, NEW.created_by_user_id)
              IS NULL THEN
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
       AND (
           effective_project_role(NEW.project_id, NEW.assigned_to_user_id)
               NOT IN ('owner', 'collaborator')
           OR effective_project_role(NEW.project_id, NEW.assigned_to_user_id)
               IS NULL
       ) THEN
        RAISE EXCEPTION
            'A task can only be assigned to a current project Owner or Collaborator';
    END IF;

    RETURN NEW;
END;
$$;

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
    IF effective_project_role(task_project_id, NEW.user_id)
       NOT IN ('owner', 'collaborator')
       OR effective_project_role(task_project_id, NEW.user_id) IS NULL THEN
        RAISE EXCEPTION
            'Only a current project Owner or Collaborator can track this task';
    END IF;

    RETURN NEW;
END;
$$;

-- Re-evaluate assignments after direct membership changes, descendant-sharing
-- changes, or hierarchy moves. Tasks remain; only now-invalid assignments clear.
CREATE OR REPLACE FUNCTION clear_invalid_todo_task_assignment()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE affected_user_id BIGINT;
BEGIN
    affected_user_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.user_id ELSE NEW.user_id END;

    UPDATE todo_tasks AS task
    SET assigned_to_user_id = NULL
    WHERE task.assigned_to_user_id = affected_user_id
      AND (
          effective_project_role(task.project_id, affected_user_id)
              NOT IN ('owner', 'collaborator')
          OR effective_project_role(task.project_id, affected_user_id) IS NULL
      );

    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION clear_hierarchy_invalid_task_assignments()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.parent_project_id IS DISTINCT FROM OLD.parent_project_id THEN
        UPDATE todo_tasks AS task
        SET assigned_to_user_id = NULL
        WHERE task.assigned_to_user_id IS NOT NULL
          AND (
              effective_project_role(task.project_id, task.assigned_to_user_id)
                  NOT IN ('owner', 'collaborator')
              OR effective_project_role(task.project_id, task.assigned_to_user_id)
                  IS NULL
          );
    END IF;

    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS projects_clear_invalid_task_assignments ON projects;
CREATE TRIGGER projects_clear_invalid_task_assignments
AFTER UPDATE OF parent_project_id ON projects
FOR EACH ROW EXECUTE FUNCTION clear_hierarchy_invalid_task_assignments();

-- CMP2-55: labels are personal classification definitions. Deleting a label
-- removes only junction rows; it never deletes the associated time entries.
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

DROP TRIGGER IF EXISTS labels_set_updated_at ON labels;
CREATE TRIGGER labels_set_updated_at
BEFORE UPDATE ON labels
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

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

CREATE OR REPLACE FUNCTION enforce_label_definition_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE owner_id BIGINT;
BEGIN
    IF TG_OP = 'DELETE' THEN
        owner_id := OLD.user_id;
    ELSE
        owner_id := NEW.user_id;
    END IF;

    IF TG_OP = 'UPDATE' AND NEW.user_id IS DISTINCT FROM OLD.user_id THEN
        RAISE EXCEPTION 'A label cannot be transferred to another user';
    END IF;

    IF subscription_tier_at(owner_id) NOT IN ('trial', 'premium') THEN
        RAISE EXCEPTION
            'An active Trial or Premium subscription is required to manage labels';
    END IF;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS labels_validate_mutation ON labels;
CREATE TRIGGER labels_validate_mutation
BEFORE INSERT OR UPDATE OR DELETE ON labels
FOR EACH ROW EXECUTE FUNCTION enforce_label_definition_mutation();

CREATE OR REPLACE FUNCTION enforce_time_entry_label()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE target_time_entry_id BIGINT;
        target_label_id BIGINT;
        entry_user_id BIGINT;
        label_user_id BIGINT;
BEGIN
    IF TG_OP = 'DELETE' THEN
        target_time_entry_id := OLD.time_entry_id;
        target_label_id := OLD.label_id;
    ELSE
        target_time_entry_id := NEW.time_entry_id;
        target_label_id := NEW.label_id;
    END IF;

    SELECT user_id INTO entry_user_id
    FROM time_entries
    WHERE time_entry_id = target_time_entry_id;

    SELECT user_id INTO label_user_id
    FROM labels
    WHERE label_id = target_label_id;

    IF entry_user_id IS NULL OR label_user_id IS NULL THEN
        RAISE EXCEPTION 'The Time Entry or label does not exist';
    END IF;

    IF entry_user_id <> label_user_id THEN
        RAISE EXCEPTION
            'A user can apply only their own labels to their own Time Entry';
    END IF;

    IF subscription_tier_at(entry_user_id) NOT IN ('trial', 'premium') THEN
        RAISE EXCEPTION
            'An active Trial or Premium subscription is required to change labels';
    END IF;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS time_entry_labels_validate ON time_entry_labels;
CREATE TRIGGER time_entry_labels_validate
BEFORE INSERT OR UPDATE ON time_entry_labels
FOR EACH ROW EXECUTE FUNCTION enforce_time_entry_label();

COMMIT;
