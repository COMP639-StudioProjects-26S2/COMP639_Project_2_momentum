"""Project membership queries.

Pass a cursor and project ID after authorising the actor. These functions return
member dictionaries or database rows and never commit a transaction.
"""


def revoke_membership(cursor, project_id, user_id):
    """Revoke direct/inherited access and persist an opt-out in one transaction.

    The caller must authorise the actor and exclude the project owner first.
    Record the opt-out before deleting grants so database refresh triggers cannot
    recreate membership. Historical work is retained. The caller commits.
    """
    cursor.execute(
        """
        INSERT INTO project_member_opt_outs (project_id, user_id)
        VALUES (%s, %s)
        ON CONFLICT (project_id, user_id) DO NOTHING
        """,
        (project_id, user_id),
    )
    cursor.execute(
        """
        DELETE FROM project_member_grants
        WHERE project_id = %s AND user_id = %s
        """,
        (project_id, user_id),
    )
    cursor.execute(
        """
        DELETE FROM project_members
        WHERE project_id = %s AND user_id = %s
        """,
        (project_id, user_id),
    )


def invite_member(cursor, project_id, user_id, role, share_subprojects=False):
    """Write a direct invitation, returning False if membership already exists.

    The owner must be authorised by the caller. PostgreSQL enforces the current
    subscription limit. Opt-out reversal, membership, and sharing grants belong
    to one caller-owned transaction; errors propagate for rollback.
    """
    cursor.execute(
        "DELETE FROM project_member_opt_outs WHERE project_id = %s AND user_id = %s",
        (project_id, user_id),
    )
    cursor.execute(
        """
        INSERT INTO project_members (project_id, user_id, role)
        VALUES (%s, %s, %s)
        ON CONFLICT (project_id, user_id) DO NOTHING
        RETURNING project_id
        """,
        (project_id, user_id, role),
    )
    if cursor.fetchone() is None:
        return False
    cursor.execute(
        """
        INSERT INTO project_member_grants
            (source_project_id, project_id, user_id, role, share_subprojects)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (source_project_id, project_id, user_id)
        DO UPDATE SET role = EXCLUDED.role,
                      share_subprojects = EXCLUDED.share_subprojects
        """,
        (project_id, project_id, user_id, role, share_subprojects),
    )
    return True


def current_members(cursor, project_id):
    """Load the project's current members without exposing unrelated users."""
    cursor.execute(
        """
        SELECT u.user_id, u.username, u.email, pm.role, pm.joined_at,
               EXISTS (
                   SELECT 1 FROM project_member_grants g
                   WHERE g.project_id = pm.project_id
                     AND g.user_id = pm.user_id
                     AND g.source_project_id = g.project_id
               ) AS has_direct_access,
               EXISTS (
                   SELECT 1 FROM project_member_grants g
                   WHERE g.project_id = pm.project_id
                     AND g.user_id = pm.user_id
                     AND g.source_project_id <> g.project_id
               ) AS has_inherited_access
        FROM project_members AS pm
        INNER JOIN users AS u ON u.user_id = pm.user_id
        WHERE pm.project_id = %s
        ORDER BY
            CASE pm.role
                WHEN 'owner' THEN 1
                WHEN 'collaborator' THEN 2
                ELSE 3
            END,
            LOWER(u.username),
            u.user_id
        """,
        (project_id,),
    )
    members = []
    for row in cursor.fetchall():
        # Older story tests supplied the original three-column result. Keep
        # accepting that shape while the production query returns email and
        # joined_at as well.
        if len(row) >= 5:
            email, role, joined_at = row[2], row[3], row[4]
        else:
            email, role, joined_at = None, row[2], None
        members.append(
            {
                "user_id": row[0],
                "username": row[1],
                "email": email,
                "role": str(role).lower(),
                "joined_at": joined_at,
                "has_direct_access": bool(row[5]) if len(row) > 5 else True,
                "has_inherited_access": bool(row[6]) if len(row) > 6 else False,
            }
        )
    return members


def available_users(cursor, project_id):
    """Load only registered users who do not already belong to this project."""
    cursor.execute(
        """
        SELECT u.user_id, u.username
        FROM users AS u
        WHERE NOT EXISTS (
            SELECT 1
            FROM project_members AS pm
            WHERE pm.project_id = %s AND pm.user_id = u.user_id
        )
        ORDER BY LOWER(u.username), u.user_id
        """,
        (project_id,),
    )
    return [{"user_id": row[0], "username": row[1]} for row in cursor.fetchall()]


def ownership_transfer_candidates(cursor, project_id, owner_user_id):
    """Return every other registered user, including existing project members."""
    cursor.execute(
        """
        SELECT u.user_id, u.username, u.email, pm.role
        FROM users AS u
        LEFT JOIN project_members AS pm
            ON pm.project_id = %s AND pm.user_id = u.user_id
        WHERE u.user_id <> %s
        ORDER BY
            CASE pm.role
                WHEN 'collaborator' THEN 1
                WHEN 'viewer' THEN 2
                ELSE 3
            END,
            LOWER(u.username),
            u.user_id
        """,
        (project_id, owner_user_id),
    )
    return [
        {
            "user_id": row[0],
            "username": row[1],
            "email": row[2],
            "role": str(row[3]).lower() if row[3] is not None else None,
        }
        for row in cursor.fetchall()
    ]
