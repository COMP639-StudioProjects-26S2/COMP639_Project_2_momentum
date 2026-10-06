-- CMP2-51: direct membership grants may flow down to all descendants.
BEGIN;

-- Keep this migration safe when CMP2-50 is merged in a different branch/order.
ALTER TABLE projects ADD COLUMN IF NOT EXISTS parent_project_id BIGINT
    REFERENCES projects(project_id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS projects_parent_project_id_index
    ON projects (parent_project_id);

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

-- Existing non-owner memberships become independent direct grants.
INSERT INTO project_member_grants
    (source_project_id, project_id, user_id, role, share_subprojects)
SELECT project_id, project_id, user_id, role, FALSE
FROM project_members
WHERE role <> 'owner'
ON CONFLICT (source_project_id, project_id, user_id) DO NOTHING;

CREATE OR REPLACE FUNCTION refresh_effective_project_member(
    p_project_id BIGINT,
    p_user_id BIGINT
) RETURNS VOID LANGUAGE plpgsql AS $$
DECLARE effective_role project_role;
BEGIN
    IF EXISTS (
        SELECT 1 FROM project_members
        WHERE project_id = p_project_id AND user_id = p_user_id AND role = 'owner'
    ) THEN
        RETURN;
    END IF;

    SELECT CASE WHEN COUNT(*) = 0 THEN NULL
                WHEN BOOL_OR(role = 'collaborator')
                    THEN 'collaborator'::project_role
                ELSE 'viewer'::project_role END
    INTO effective_role
    FROM project_member_grants
    WHERE project_id = p_project_id AND user_id = p_user_id;

    IF effective_role IS NULL THEN
        DELETE FROM project_members
        WHERE project_id = p_project_id AND user_id = p_user_id AND role <> 'owner';
    ELSE
        INSERT INTO project_members (project_id, user_id, role)
        VALUES (p_project_id, p_user_id, effective_role)
        ON CONFLICT (project_id, user_id) DO UPDATE SET role = EXCLUDED.role
        WHERE project_members.role <> 'owner';
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION sync_project_member_grant()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        PERFORM refresh_effective_project_member(OLD.project_id, OLD.user_id);
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        PERFORM refresh_effective_project_member(NEW.project_id, NEW.user_id);
    END IF;
    RETURN NULL;
END;
$$;
DROP TRIGGER IF EXISTS project_member_grants_sync_membership ON project_member_grants;
CREATE TRIGGER project_member_grants_sync_membership
AFTER INSERT OR UPDATE OR DELETE ON project_member_grants
FOR EACH ROW EXECUTE FUNCTION sync_project_member_grant();

CREATE OR REPLACE FUNCTION propagate_project_member_grant()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.source_project_id = OLD.project_id THEN
            DELETE FROM project_member_grants
            WHERE source_project_id = OLD.source_project_id
              AND project_id <> OLD.source_project_id
              AND user_id = OLD.user_id;
        END IF;
        RETURN NULL;
    END IF;

    IF NEW.source_project_id = NEW.project_id AND NEW.share_subprojects THEN
        WITH RECURSIVE descendants AS (
            SELECT project_id FROM projects WHERE parent_project_id = NEW.project_id
            UNION ALL
            SELECT p.project_id FROM projects p
            JOIN descendants d ON p.parent_project_id = d.project_id
        )
        INSERT INTO project_member_grants
            (source_project_id, project_id, user_id, role, share_subprojects)
        SELECT NEW.source_project_id, project_id, NEW.user_id, NEW.role, FALSE
        FROM descendants
        ON CONFLICT (source_project_id, project_id, user_id)
        DO UPDATE SET role = EXCLUDED.role;
    ELSIF NEW.source_project_id = NEW.project_id AND NOT NEW.share_subprojects THEN
        DELETE FROM project_member_grants
        WHERE source_project_id = NEW.source_project_id
          AND project_id <> NEW.source_project_id
          AND user_id = NEW.user_id;
    END IF;
    RETURN NULL;
END;
$$;
DROP TRIGGER IF EXISTS project_member_grants_propagate ON project_member_grants;
CREATE TRIGGER project_member_grants_propagate
AFTER INSERT OR UPDATE OF role, share_subprojects OR DELETE ON project_member_grants
FOR EACH ROW EXECUTE FUNCTION propagate_project_member_grant();

-- Rebuild inherited grants whenever a project subtree is attached or moved.
CREATE OR REPLACE FUNCTION rebuild_subtree_member_grants()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    WITH RECURSIVE subtree AS (
        SELECT NEW.project_id AS project_id
        UNION ALL
        SELECT p.project_id FROM projects p
        JOIN subtree s ON p.parent_project_id = s.project_id
    )
    DELETE FROM project_member_grants g
    USING subtree s
    WHERE g.project_id = s.project_id AND g.source_project_id <> g.project_id;

    WITH RECURSIVE subtree AS (
        SELECT NEW.project_id AS project_id
        UNION ALL
        SELECT p.project_id FROM projects p
        JOIN subtree s ON p.parent_project_id = s.project_id
    ), ancestry AS (
        SELECT s.project_id AS target_project_id, p.parent_project_id AS ancestor_id
        FROM subtree s JOIN projects p ON p.project_id = s.project_id
        UNION ALL
        SELECT a.target_project_id, p.parent_project_id
        FROM ancestry a JOIN projects p ON p.project_id = a.ancestor_id
        WHERE a.ancestor_id IS NOT NULL
    )
    INSERT INTO project_member_grants
        (source_project_id, project_id, user_id, role, share_subprojects)
    SELECT g.source_project_id, a.target_project_id, g.user_id, g.role, FALSE
    FROM ancestry a
    JOIN project_member_grants g
      ON g.project_id = a.ancestor_id
     AND g.source_project_id = g.project_id
     AND g.share_subprojects
    WHERE a.ancestor_id IS NOT NULL
    ON CONFLICT (source_project_id, project_id, user_id)
    DO UPDATE SET role = EXCLUDED.role;
    RETURN NULL;
END;
$$;
DROP TRIGGER IF EXISTS projects_rebuild_inherited_members ON projects;
CREATE TRIGGER projects_rebuild_inherited_members
AFTER UPDATE OF parent_project_id ON projects
FOR EACH ROW
WHEN (OLD.parent_project_id IS DISTINCT FROM NEW.parent_project_id)
EXECUTE FUNCTION rebuild_subtree_member_grants();

COMMIT;
