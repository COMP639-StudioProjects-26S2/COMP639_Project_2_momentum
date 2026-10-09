-- CMP2-50: paid subscribers can organise accessible projects into four levels.
BEGIN;

ALTER TABLE projects
    ADD COLUMN IF NOT EXISTS parent_project_id BIGINT
        REFERENCES projects(project_id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS projects_parent_project_id_index
    ON projects (parent_project_id);

CREATE OR REPLACE FUNCTION validate_project_hierarchy()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    owner_id BIGINT;
    ancestor_depth INTEGER;
    descendant_depth INTEGER;
BEGIN
    IF NEW.parent_project_id IS NULL
       OR NEW.parent_project_id IS NOT DISTINCT FROM OLD.parent_project_id THEN
        RETURN NEW;
    END IF;

    IF NEW.parent_project_id = NEW.project_id THEN
        RAISE EXCEPTION 'A project cannot be its own parent';
    END IF;

    SELECT user_id INTO owner_id
    FROM project_members
    WHERE project_id = NEW.project_id AND role = 'owner';

    IF owner_id IS NULL OR subscription_tier_at(owner_id) NOT IN ('trial', 'premium') THEN
        RAISE EXCEPTION 'An active Trial or Premium subscription is required to create a sub-project';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM project_members
        WHERE project_id = NEW.parent_project_id AND user_id = owner_id
    ) THEN
        RAISE EXCEPTION 'The parent project must be accessible to the project owner';
    END IF;

    WITH RECURSIVE ancestors AS (
        SELECT project_id, parent_project_id, 1 AS depth
        FROM projects WHERE project_id = NEW.parent_project_id
        UNION ALL
        SELECT p.project_id, p.parent_project_id, a.depth + 1
        FROM projects p JOIN ancestors a ON p.project_id = a.parent_project_id
    )
    SELECT COALESCE(MAX(depth), 0)
    INTO ancestor_depth
    FROM ancestors;

    IF EXISTS (
        WITH RECURSIVE ancestors AS (
            SELECT project_id, parent_project_id FROM projects
            WHERE project_id = NEW.parent_project_id
            UNION ALL
            SELECT p.project_id, p.parent_project_id
            FROM projects p JOIN ancestors a ON p.project_id = a.parent_project_id
        )
        SELECT 1 FROM ancestors WHERE project_id = NEW.project_id
    ) THEN
        RAISE EXCEPTION 'Project hierarchy cannot contain a cycle';
    END IF;

    WITH RECURSIVE descendants AS (
        SELECT project_id, 1 AS depth FROM projects WHERE project_id = NEW.project_id
        UNION ALL
        SELECT p.project_id, d.depth + 1
        FROM projects p JOIN descendants d ON p.parent_project_id = d.project_id
    )
    SELECT COALESCE(MAX(depth), 1) INTO descendant_depth FROM descendants;

    IF ancestor_depth + descendant_depth > 4 THEN
        RAISE EXCEPTION 'Project hierarchy cannot be more than four levels';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS projects_validate_hierarchy ON projects;
CREATE TRIGGER projects_validate_hierarchy
BEFORE UPDATE OF parent_project_id ON projects
FOR EACH ROW EXECUTE FUNCTION validate_project_hierarchy();

COMMIT;
