-- Better Classification epic database foundation, PostgreSQL 14+.
-- Run after database_schema.sql and migrations 001 through 006.
--
-- Adds:
--   * nested projects with a maximum depth of four levels;
--   * optional project-role inheritance through sub-projects;
--   * safe helpers for displaying paths and expanding report scopes; and
--   * user-owned labels that can be attached to time entries.
--
-- This migration is intentionally repeatable. Application routes must still
-- enforce the acting user's permissions and the Free-tier active-project limit.

BEGIN;

-- ---------------------------------------------------------------------------
-- Nested projects
-- ---------------------------------------------------------------------------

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

-- Prevent self-parenting, circular hierarchies, and hierarchy depth greater
-- than four levels. Existing descendants are included when validating a move.
CREATE OR REPLACE FUNCTION enforce_project_hierarchy()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    ancestor_count INTEGER := 0;
    descendant_depth INTEGER := 0;
    creates_cycle BOOLEAN := FALSE;
BEGIN
    IF NEW.parent_project_id IS NULL THEN
        RETURN NEW;
    END IF;

    IF NEW.parent_project_id = NEW.project_id THEN
        RAISE EXCEPTION 'A project cannot be its own parent';
    END IF;

    -- Lock the selected parent while the hierarchy is validated.
    PERFORM 1
    FROM projects
    WHERE project_id = NEW.parent_project_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'The selected parent project does not exist';
    END IF;

    WITH RECURSIVE ancestors AS (
        SELECT p.project_id,
               p.parent_project_id,
               1 AS distance,
               ARRAY[p.project_id]::BIGINT[] AS visited
        FROM projects AS p
        WHERE p.project_id = NEW.parent_project_id

        UNION ALL

        SELECT parent.project_id,
               parent.parent_project_id,
               ancestors.distance + 1,
               ancestors.visited || parent.project_id
        FROM ancestors
        JOIN projects AS parent
          ON parent.project_id = ancestors.parent_project_id
        WHERE NOT parent.project_id = ANY(ancestors.visited)
    )
    SELECT COALESCE(MAX(distance), 0),
           COALESCE(BOOL_OR(project_id = NEW.project_id), FALSE)
    INTO ancestor_count, creates_cycle
    FROM ancestors;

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

-- ---------------------------------------------------------------------------
-- Sharing projects with their descendants
-- ---------------------------------------------------------------------------

ALTER TABLE project_members
    ADD COLUMN IF NOT EXISTS include_subprojects BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE project_member_invitations
    ADD COLUMN IF NOT EXISTS include_subprojects BOOLEAN NOT NULL DEFAULT FALSE;

-- A project owner is always a direct membership and is never inherited.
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

-- Returns the strongest role supplied directly on the selected project or
-- inherited from an ancestor shared with its sub-projects.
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

-- Builds only the contiguous path the requesting user can access. Recursion
-- stops at the first inaccessible ancestor to avoid leaking project names.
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
               accessible_lineage.distance + 1
        FROM accessible_lineage
        JOIN projects AS parent
          ON parent.project_id = accessible_lineage.parent_project_id
        WHERE effective_project_role(parent.project_id, p_user_id) IS NOT NULL
    )
    SELECT STRING_AGG(name, ' > ' ORDER BY distance DESC)
    FROM accessible_lineage;
$$;

-- Expands a report selection to the descendants visible to the requesting
-- user. The root may be included or excluded by the caller.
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

-- Enabling inherited sharing is premium-only. Disabling it remains possible
-- after expiry so project owners can always revoke inherited access.
CREATE OR REPLACE FUNCTION enforce_subproject_share_subscription()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    owner_id BIGINT;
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
        WHERE project_id = NEW.project_id
          AND role = 'owner';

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

-- ---------------------------------------------------------------------------
-- Personal labels for time entries
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS labels (
    label_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    name VARCHAR(80) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT labels_name_not_blank CHECK (btrim(name) <> '')
);

-- Normalise surrounding whitespace and prevent case-only duplicates per user.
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

-- Label definitions are personal premium features and cannot be transferred.
CREATE OR REPLACE FUNCTION enforce_label_definition_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    owner_id BIGINT;
BEGIN
    owner_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.user_id ELSE NEW.user_id END;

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

-- A user may attach only their own labels to their own time entries. Applying
-- or replacing a label is premium-only. Deleting an existing association is
-- intentionally allowed after expiry so a user can remove classification.
CREATE OR REPLACE FUNCTION enforce_time_entry_label()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    entry_user_id BIGINT;
    label_user_id BIGINT;
BEGIN
    SELECT user_id
    INTO entry_user_id
    FROM time_entries
    WHERE time_entry_id = NEW.time_entry_id;

    SELECT user_id
    INTO label_user_id
    FROM labels
    WHERE label_id = NEW.label_id;

    IF entry_user_id IS NULL OR label_user_id IS NULL THEN
        RAISE EXCEPTION 'The time entry or label does not exist';
    END IF;

    IF entry_user_id <> label_user_id THEN
        RAISE EXCEPTION
            'A user can apply only their own labels to their own time entries';
    END IF;

    IF subscription_tier_at(entry_user_id) NOT IN ('trial', 'premium') THEN
        RAISE EXCEPTION
            'An active Trial or Premium subscription is required to apply labels';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS time_entry_labels_validate ON time_entry_labels;
CREATE TRIGGER time_entry_labels_validate
BEFORE INSERT OR UPDATE ON time_entry_labels
FOR EACH ROW EXECUTE FUNCTION enforce_time_entry_label();

COMMIT;
