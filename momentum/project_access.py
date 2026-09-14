"""Shared project-membership access helpers."""

from flask import abort


OWNER_ROLE = "owner"
COLLABORATOR_ROLE = "collaborator"
VIEWER_ROLE = "viewer"
LEAVABLE_ROLES = frozenset((COLLABORATOR_ROLE, VIEWER_ROLE))


def require_project_role(cursor, project_id, user_id):
    """Return a live membership role, hiding the project from non-members."""
    cursor.execute(
        """
        SELECT role
        FROM project_members
        WHERE project_id = %s AND user_id = %s
        """,
        (project_id, user_id),
    )
    membership = cursor.fetchone()
    if membership is None:
        abort(404)
    return membership[0]
