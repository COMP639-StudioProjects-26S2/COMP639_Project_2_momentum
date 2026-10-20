"""Shared project-membership access helpers."""

from flask import abort, session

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


def accessible_project(cursor, project_id, user_id=None):
    """Return project details for a live member, including Viewers, or None.

    Supply an open cursor and project ID. user_id defaults to the authenticated
    session; explicit user IDs allow non-HTTP callers to use the same policy.
    Visibility includes archived projects; writing work uses recordable_project.
    """
    cursor.execute(
        """
        SELECT
            p.project_id,
            p.name,
            pm.role,
            p.description,
            p.cover_image_path,
            p.created_at,
            p.archived_at,
            p.parent_project_id,
            COALESCE(accessible_project_path(p.project_id, pm.user_id), p.name)
        FROM projects AS p
        INNER JOIN project_members AS pm ON pm.project_id = p.project_id
        WHERE p.project_id = %s AND pm.user_id = %s
        """,
        (project_id, session["user_id"] if user_id is None else user_id),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return {
        "project_id": row[0],
        "name": row[1],
        "current_user_role": str(row[2]).lower(),
        "description": row[3] if len(row) > 3 else None,
        "cover_image_path": row[4] if len(row) > 4 else None,
        "created_at": row[5] if len(row) > 5 else None,
        "archived_at": row[6] if len(row) > 6 else None,
        "is_archived": bool(row[6]) if len(row) > 6 else False,
        "parent_project_id": row[7] if len(row) > 7 else None,
        "project_path": row[8] if len(row) > 8 else row[1],
    }


def owner_project(cursor, project_id, user_id=None):
    """Return owner-only project details, or None without disclosing the project.

    Supply an open cursor, project ID, and optionally a user ID; omitted user IDs
    use the authenticated session. The caller owns the transaction.
    """
    cursor.execute(
        """
        SELECT p.project_id, p.name, p.description, p.cover_image_path, p.archived_at,
               p.parent_project_id
        FROM projects AS p
        INNER JOIN project_members AS pm ON pm.project_id = p.project_id
        WHERE p.project_id = %s
          AND pm.user_id = %s
          AND pm.role = 'owner'
        """,
        (project_id, session["user_id"] if user_id is None else user_id),
    )
    row = cursor.fetchone()

    # Collaborators, Viewers and non-members must not receive project details.
    if row is None:
        return None
    return {
        "project_id": row[0],
        "name": row[1],
        # Legacy tests used the third column for either description or cover.
        # Production rows now include both optional fields explicitly.
        "description": row[2] if len(row) > 2 else None,
        "cover_image_path": (
            row[3] if len(row) > 3 else row[2] if len(row) > 2 else None
        ),
        "archived_at": row[4] if len(row) > 4 else None,
        "is_archived": bool(row[4]) if len(row) > 4 else False,
        "parent_project_id": row[5] if len(row) > 5 else None,
    }


def recordable_project(cursor, project_id, user_id):
    """Return (id, accessible path, role) for an active writable project.

    Viewers, non-members, and archived projects return None. Unlike project
    visibility, this policy is for creating or changing recorded work.
    """
    cursor.execute(
        """
        SELECT projects.project_id,
               COALESCE(accessible_project_path(projects.project_id, project_members.user_id), projects.name),
               project_members.role
        FROM projects
        JOIN project_members ON project_members.project_id = projects.project_id
        WHERE projects.project_id = %s
          AND project_members.user_id = %s
          AND project_members.role IN ('owner', 'collaborator')
          AND projects.archived_at IS NULL
        """,
        (project_id, user_id),
    )
    return cursor.fetchone()
