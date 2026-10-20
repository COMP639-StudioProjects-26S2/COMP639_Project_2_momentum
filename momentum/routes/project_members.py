"""Project membership pages, invitations, ownership transfers, and removals."""

import psycopg2
from flask import (
    Blueprint,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from ..achievements import award_achievements
from ..auth import login_required
from ..db import get_db
from ..project_access import (
    LEAVABLE_ROLES,
    OWNER_ROLE,
    accessible_project,
    owner_project,
    require_project_role,
)
from ..repositories.project_members import (
    available_users,
    current_members,
    invite_member,
    ownership_transfer_candidates,
    revoke_membership,
)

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

        revoke_membership(cursor, project_id, member_id)
    connection.commit()

    if is_self_removal:
        flash("You have left the project.", "success")
        return redirect(url_for("projects.project_list"))
    flash(f"{target_username} was removed from the project.", "success")
    return redirect(url_for("projects.project_members", project_id=project_id))


FREE_MEMBER_LIMIT_MESSAGE = (
    "You have reached the Free plan limit of five other project members. "
    "Remove a member or cancel a pending invitation before adding another one, "
    "or use a Trial/Premium plan."
)


def member_limit_error_message(error):
    """Keep the intentional membership-limit error clear and safe to show."""
    message = getattr(getattr(error, "diag", None), "message_primary", None)
    if message == FREE_MEMBER_LIMIT_MESSAGE:
        return message
    return "Unable to add this member. Please try again."


@login_required
def project_members(project_id):
    """Show live membership controls appropriate to the current user's role."""
    connection = get_db()
    with connection.cursor() as cursor:
        project = accessible_project(cursor, project_id)
        if project is None:
            abort(403)
        members = current_members(cursor, project_id)

    current_role = project["current_user_role"]

    return render_template(
        "projects/project_members.html",
        project=project,
        members=members,
        current_user_id=session["user_id"],
        current_role=current_role,
        can_manage_members=current_role == OWNER_ROLE,
        can_leave_project=current_role in LEAVABLE_ROLES,
    )


@login_required
def transfer_project_ownership(project_id):
    """Show the transfer form and atomically move the sole Owner role."""
    actor_id = session["user_id"]
    connection = get_db()

    if request.method == "GET":
        with connection.cursor() as cursor:
            project = owner_project(cursor, project_id)
            if project is None:
                abort(403)
            candidates = ownership_transfer_candidates(cursor, project_id, actor_id)
        return render_template(
            "projects/transfer_ownership.html",
            project=project,
            candidates=candidates,
        )

    raw_target_user_id = request.form.get("user_id", "")

    try:
        with connection.cursor() as cursor:
            # Authorize and lock the actor before validating the requested
            # target. A non-Owner direct request is always denied with 403.
            cursor.execute(
                """
                SELECT p.name, pm.role
                FROM projects AS p
                INNER JOIN project_members AS pm
                    ON pm.project_id = p.project_id
                WHERE p.project_id = %s AND pm.user_id = %s
                FOR UPDATE OF pm
                """,
                (project_id, actor_id),
            )
            actor_membership = cursor.fetchone()
            if (
                actor_membership is None
                or str(actor_membership[1]).lower() != OWNER_ROLE
            ):
                abort(403)

            try:
                target_user_id = int(raw_target_user_id)
            except (TypeError, ValueError):
                abort(400, description="Select a valid registered user.")

            if target_user_id == actor_id:
                abort(400, description="You cannot transfer ownership to yourself.")

            cursor.execute(
                """
                SELECT user_id, username
                FROM users
                WHERE user_id = %s
                FOR UPDATE
                """,
                (target_user_id,),
            )
            target_user = cursor.fetchone()
            if target_user is None:
                abort(400, description="The selected user does not exist.")

            # The partial unique index allows only one Owner. Demote the
            # current Owner first; the exact-one-owner constraint is deferred
            # until COMMIT, so the transaction remains safe and atomic.
            cursor.execute(
                """
                UPDATE project_members
                SET role = 'collaborator'
                WHERE project_id = %s
                  AND user_id = %s
                  AND role = 'owner'
                """,
                (project_id, actor_id),
            )

            # Existing Collaborator/Viewer membership is upgraded in place,
            # preserving joined_at and preventing duplicate memberships.
            cursor.execute(
                """
                UPDATE project_members
                SET role = 'owner'
                WHERE project_id = %s AND user_id = %s
                RETURNING user_id
                """,
                (project_id, target_user_id),
            )
            existing_membership = cursor.fetchone()

            if existing_membership is None:
                cursor.execute(
                    """
                    INSERT INTO project_members (project_id, user_id, role)
                    VALUES (%s, %s, 'owner')
                    """,
                    (project_id, target_user_id),
                )

        award_achievements(
            connection,
            target_user_id,
            "owned_projects",
            project_id=project_id,
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise

    flash(
        f"Ownership transferred to {target_user[1]}. You are now a Collaborator.",
        "success",
    )
    return redirect(url_for("projects.project_members", project_id=project_id))


@login_required
def add_project_member(project_id):
    """Allow a project owner to add a collaborator or viewer."""
    connection = get_db()
    form = {
        "user_id": request.form.get("user_id", ""),
        "role": request.form.get("role", "").strip().lower(),
        "share_subprojects": request.form.get("share_subprojects") == "1",
    }
    errors = []
    status_code = 200

    with connection.cursor() as cursor:
        project = owner_project(cursor, project_id)
        if project is None:
            abort(403)

        if request.method == "POST":
            try:
                target_user_id = int(form["user_id"])
            except (TypeError, ValueError):
                target_user_id = None
                errors.append("Select a registered user.")

            if form["role"] not in {"collaborator", "viewer"}:
                errors.append("Select either the Collaborator or Viewer role.")

            if target_user_id == session["user_id"]:
                errors.append(
                    "You are already the Owner and cannot add yourself again."
                )

            if errors:
                status_code = 400
            else:
                cursor.execute(
                    """
                    SELECT u.user_id, u.username
                    FROM users AS u
                    WHERE u.user_id = %s
                    """,
                    (target_user_id,),
                )
                target_user = cursor.fetchone()
                if target_user is None:
                    errors.append("The selected user could not be found.")
                    status_code = 404
                else:
                    try:
                        added = invite_member(
                            cursor,
                            project_id,
                            target_user_id,
                            form["role"],
                            form["share_subprojects"],
                        )
                        if added:
                            connection.commit()
                    except psycopg2.Error as error:
                        connection.rollback()
                        errors.append(member_limit_error_message(error))
                        status_code = 409
                    else:
                        if not added:
                            connection.rollback()
                            errors.append(
                                f"{target_user[1]} already has access to this project."
                            )
                            status_code = 409
                        else:
                            scope = (
                                " and shared with all sub-projects"
                                if form["share_subprojects"]
                                else ""
                            )
                            flash(
                                f"{target_user[1]} was added as "
                                f"{form['role'].title()}{scope}.",
                                "success",
                            )
                            return redirect(
                                url_for(
                                    "projects.project_members", project_id=project_id
                                )
                            )

        users_to_add = available_users(cursor, project_id)

    return (
        render_template(
            "projects/add_project_member.html",
            project=project,
            available_users=users_to_add,
            form=form,
            errors=errors,
        ),
        status_code,
    )


def register_project_routes(projects_blueprint):
    """Attach membership handlers while retaining existing projects.* endpoints."""
    projects_blueprint.add_url_rule(
        "/<int:project_id>/members", view_func=project_members
    )
    projects_blueprint.add_url_rule(
        "/<int:project_id>/members/add",
        view_func=add_project_member,
        methods=("GET", "POST"),
    )
    projects_blueprint.add_url_rule(
        "/<int:project_id>/transfer-ownership",
        view_func=transfer_project_ownership,
        methods=("GET", "POST"),
    )
