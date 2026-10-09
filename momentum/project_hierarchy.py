"""Shared helpers for hierarchy-aware project labels and report scopes."""

from .db import get_db


PROJECT_HIERARCHY_FIELDS = (
    "project",
    "level_2",
    "level_3",
    "level_4",
)


def project_hierarchy_columns(path):
    """Split an accessible path into stable root/sub-project export columns."""
    parts = [part.strip() for part in str(path or "").split(" / ") if part.strip()]
    return tuple((parts + [""] * len(PROJECT_HIERARCHY_FIELDS))[:4])


def include_subprojects_requested(source):
    """Return whether a submitted report should include accessible descendants."""
    return source.get("include_subprojects") in {"1", "true", "on", "yes"}


def expand_accessible_project_ids(user_id, project_ids, connection=None):
    """Expand selected projects to descendants the user may contribute to.

    Traversal follows the hierarchy independently of membership, but the final
    result is restricted to Owner/Collaborator memberships.  This permits an
    accessible descendant beneath an inaccessible intermediate parent without
    exposing that parent's data.
    """
    project_ids = list(dict.fromkeys(project_ids))
    if not project_ids:
        return []
    connection = connection or get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            WITH RECURSIVE descendants AS (
                SELECT project_id
                FROM projects
                WHERE project_id = ANY(%s)
                UNION
                SELECT child.project_id
                FROM projects AS child
                INNER JOIN descendants AS parent
                    ON child.parent_project_id = parent.project_id
            )
            SELECT DISTINCT descendants.project_id
            FROM descendants
            INNER JOIN project_members AS pm
                ON pm.project_id = descendants.project_id
               AND pm.user_id = %s
               AND pm.role IN ('owner', 'collaborator')
            ORDER BY descendants.project_id
            """,
            (project_ids, user_id),
        )
        return [row[0] for row in cursor.fetchall()]

