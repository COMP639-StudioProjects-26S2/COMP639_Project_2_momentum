-- CMP2-52: accessible hierarchy labels for time tracking and exports.
BEGIN;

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
        SELECT 1
        FROM project_members AS pm
        WHERE pm.project_id = a.project_id
          AND pm.user_id = actor_user_id
    );
$$;

COMMENT ON FUNCTION accessible_project_path(BIGINT, BIGINT) IS
    'Returns only the names in a project path that are accessible to the actor.';

COMMIT;
