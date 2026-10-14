"""Routes for removing project members or leaving a project."""

from flask import Blueprint, abort, flash, redirect, session, url_for

from ..db import get_db
from ..project_access import LEAVABLE_ROLES, OWNER_ROLE, require_project_role
from .projects import login_required


bp = Blueprint("project_members", __name__)


@bp.post("/projects/<int:project_id>/members/<int:member_id>/remove")
@login_required
def remove_member(project_id, member_id):
    """Apply live project-role rules before removing a membership."""
    actor_id = session["user_id"]

    connection = get_db()
    with connection.cursor() as cursor:
        actor_role = require_project_role(cursor, project_id, actor_id)
        is_self_removal = actor_id == member_id

        if is_self_removal and actor_role == OWNER_ROLE:
            flash("Transfer project ownership before leaving this project.", "warning")
            return redirect(url_for("projects.project_members", project_id=project_id))
        if is_self_removal and actor_role not in LEAVABLE_ROLES:
            abort(403)
        if not is_self_removal and actor_role != OWNER_ROLE:
            abort(403)

        cursor.execute(
            """
            SELECT u.username, pm.role
            FROM project_members pm
            JOIN users u ON u.user_id = pm.user_id
            WHERE pm.project_id = %s AND pm.user_id = %s
            """,
            (project_id, member_id),
        )
        target = cursor.fetchone()
        if target is None:
            abort(404)
        target_username, target_role = target
        if target_role == OWNER_ROLE:
            flash("The project owner cannot be removed.", "warning")
            return redirect(url_for("projects.project_members", project_id=project_id))

        # A user may have both direct and inherited grants for a nested project.
        # Removing only the direct grant leaves the effective membership alive.
        # Remove the materialised membership, record a durable project-level
        # revocation, then remove every grant targeting this project. Historical
        # time entries deliberately remain untouched.
        cursor.execute(
            """
            WITH removed_grants AS (
                DELETE FROM project_member_grants
                WHERE source_project_id = %s
                  AND project_id = %s
                  AND user_id = %s
            )
            DELETE FROM project_members
            WHERE project_id = %s AND user_id = %s
              AND NOT EXISTS (
                  SELECT 1 FROM project_member_grants
                  WHERE project_id = %s AND user_id = %s
              )
            """,
            (
                project_id,
                project_id,
                member_id,
                project_id,
                member_id,
                project_id,
                member_id,
            ),
        )
        cursor.execute(
            """
            INSERT INTO project_member_opt_outs (project_id, user_id)
            VALUES (%s, %s)
            ON CONFLICT (project_id, user_id) DO NOTHING
            """,
            (project_id, member_id),
        )
        cursor.execute(
            """
            DELETE FROM project_member_grants
            WHERE project_id = %s AND user_id = %s
            """,
            (project_id, member_id),
        )
    connection.commit()

    if is_self_removal:
        flash("You have left the project.", "success")
        return redirect(url_for("projects.project_list"))
    flash(f"{target_username} was removed from the project.", "success")
    return redirect(url_for("projects.project_members", project_id=project_id))
