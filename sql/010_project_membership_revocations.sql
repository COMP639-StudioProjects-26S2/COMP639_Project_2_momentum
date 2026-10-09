-- Ensure leaving/removal cannot be undone by an inherited nested-project grant.
BEGIN;

CREATE TABLE IF NOT EXISTS project_member_opt_outs (
    project_id BIGINT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (project_id, user_id)
);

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

    IF EXISTS (
        SELECT 1 FROM project_member_opt_outs
        WHERE project_id = p_project_id AND user_id = p_user_id
    ) THEN
        DELETE FROM project_members
        WHERE project_id = p_project_id AND user_id = p_user_id AND role <> 'owner';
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

COMMIT;
