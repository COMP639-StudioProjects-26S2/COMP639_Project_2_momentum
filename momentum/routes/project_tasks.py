"""Project task creation and task-list routes for CMP2-25 and CMP2-26."""

from datetime import date, datetime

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

from ..metrics import save_task_target
from ..db import get_db
from .projects import accessible_project, login_required
from .time_entries import user_time_zone

bp = Blueprint("project_tasks", __name__)


def _task_form(source):
    """Normalise the task fields before validation or redisplay."""
    return {
        "title": " ".join(source.get("title", "").split()),
        "description": source.get("description", "").strip(),
        "due_date": source.get("due_date", "").strip(),
        "metric_action": source.get("metric_action", "keep").strip(),
        "metric_id": source.get("metric_id", "").strip(),
        "metric_target": source.get("metric_target", "").strip(),
        "history_mode": source.get("history_mode", "latest_10").strip(),
    }


def validate_task_form(source):
    """Return a cleaned task form and plain-language validation errors."""
    form = _task_form(source)
    errors = []

    if not form["title"]:
        errors.append("Enter a task title.")
    elif len(form["title"]) > 150:
        errors.append("Task title must be 150 characters or fewer.")

    if not form["description"]:
        errors.append("Enter a task description.")

    if form["due_date"]:
        try:
            date.fromisoformat(form["due_date"])
        except ValueError:
            errors.append("Enter a valid due date.")

    return form, errors


def _project_for_task(cursor, project_id):
    """Load the project and enforce the server-side task permission."""
    project = accessible_project(cursor, project_id)
    if project is None:
        abort(403)
    return project


def _task_for_management(cursor, project_id, task_id, *, lock=False):
    """Return one visible task and the creator's current entitlement."""
    query = """
        SELECT
            task.task_id,
            task.project_id,
            task.created_by_user_id,
            task.assigned_to_user_id,
            task.title,
            task.description,
            task.due_date,
            task.status,
            subscription_tier_at(task.created_by_user_id),
            creator.username
        FROM todo_tasks AS task
        INNER JOIN users AS creator ON creator.user_id = task.created_by_user_id
        WHERE task.task_id = %s
          AND task.project_id = %s
          AND task.deleted_at IS NULL
    """
    if lock:
        query += " FOR UPDATE"
    cursor.execute(query, (task_id, project_id))
    row = cursor.fetchone()
    if row is None:
        abort(404)
    return {
        "task_id": row[0],
        "project_id": row[1],
        "created_by_user_id": row[2],
        "assigned_to_user_id": row[3],
        "title": row[4],
        "description": row[5],
        "due_date": row[6],
        "status": row[7],
        "creator_tier": row[8],
        "creator": row[9],
    }


def _can_manage_task(project, task):
    """Allow a live project Owner or the current task creator to modify it."""
    role = project["current_user_role"]
    if project["is_archived"] or role not in {"owner", "collaborator"}:
        return False
    return role == "owner" or task["created_by_user_id"] == session["user_id"]


def _can_delete_task(project, task):
    """A locked task may be deleted by its creator or current project Owner.

    _project_for_task has already checked current membership. Expiry must not
    prevent cleanup, including when the creator is now a Viewer.
    """
    if task["creator_tier"] not in {"trial", "premium"}:
        return (
            project["current_user_role"] == "owner"
            or task["created_by_user_id"] == session["user_id"]
        )
    return _can_manage_task(project, task)


def _assignable_members(cursor, project_id):
    """Return current Owners and Collaborators as safe assignment choices."""
    cursor.execute(
        """
        SELECT users.user_id, users.username, project_members.role
        FROM project_members
        INNER JOIN users ON users.user_id = project_members.user_id
        WHERE project_members.project_id = %s
          AND project_members.role IN ('owner', 'collaborator')
        ORDER BY
            CASE project_members.role WHEN 'owner' THEN 1 ELSE 2 END,
            LOWER(users.username),
            users.user_id
        """,
        (project_id,),
    )
    return [
        {"user_id": row[0], "username": row[1], "role": row[2]}
        for row in cursor.fetchall()
    ]


def _task_edit_form(source, assignable_members):
    """Validate editable task details and a current actionable assignee."""
    form, errors = validate_task_form(source)
    assignee_value = source.get("assigned_to_user_id", "").strip()
    form["assigned_to_user_id"] = assignee_value
    assignee_id = None
    if assignee_value:
        try:
            assignee_id = int(assignee_value)
        except ValueError:
            errors.append("Select a valid assignee.")
        else:
            eligible_ids = {member["user_id"] for member in assignable_members}
            if assignee_id not in eligible_ids:
                errors.append(
                    "Select a current project Owner or Collaborator as assignee."
                )
    return form, assignee_id, errors


def task_is_overdue(task, today=None):
    """Return whether an unfinished task was scheduled before the viewer's today."""
    scheduled_date = task["due_date"]
    if task["status"] == "completed" or scheduled_date is None:
        return False
    if isinstance(scheduled_date, str):
        scheduled_date = date.fromisoformat(scheduled_date)
    return scheduled_date < (today or datetime.now(user_time_zone()).date())


def has_active_task_tier(cursor, user_id):
    """Return whether the user has an active Trial or Premium entitlement."""
    cursor.execute("SELECT subscription_tier_at(%s)", (user_id,))
    row = cursor.fetchone()
    return bool(row and row[0] in {"trial", "premium"})


@bp.get("/projects/<int:project_id>/tasks")
@login_required
def task_list(project_id):
    """Show Tasks, including overdue work, to every current project member."""
    connection = get_db()
    with connection.cursor() as cursor:
        project = _project_for_task(cursor, project_id)
        can_create_task = (
            project["current_user_role"] in {"owner", "collaborator"}
            and not project["is_archived"]
            and has_active_task_tier(cursor, session["user_id"])
        )

        cursor.execute(
            """
            SELECT
                task.task_id,
                task.title,
                task.description,
                task.status,
                task.due_date,
                task.created_at,
                creator.username,
                assignee.username
            FROM todo_tasks AS task
            INNER JOIN users AS creator ON creator.user_id = task.created_by_user_id
            LEFT JOIN users AS assignee ON assignee.user_id = task.assigned_to_user_id
            WHERE task.project_id = %s AND task.deleted_at IS NULL
            ORDER BY
                CASE WHEN task.status IN ('pending', 'in_progress') THEN 1 ELSE 2 END,
                task.due_date NULLS LAST,
                task.task_id DESC
            """,
            (project_id,),
        )
        tasks = [
            {
                "task_id": row[0],
                "title": row[1],
                "description": row[2],
                "status": row[3],
                "due_date": row[4],
                "created_at": row[5],
                # The shorter row is accepted to keep the CMP2-25 task-list
                # test fixture compatible while databases return both names.
                "creator": row[6] if len(row) > 6 else None,
                "assignee": row[7] if len(row) > 7 else None,
            }
            for row in cursor.fetchall()
        ]

    today = datetime.now(user_time_zone()).date()
    for task in tasks:
        task["is_overdue"] = task_is_overdue(task, today)

    return render_template(
        "projects/task_list.html",
        project=project,
        tasks=tasks,
        can_create_task=can_create_task,
    )


@bp.route("/projects/<int:project_id>/tasks/new", methods=("GET", "POST"))
@login_required
def create_task(project_id):
    """Create a pending task inside a project for an owner or collaborator."""
    connection = get_db()
    with connection.cursor() as cursor:
        project = _project_for_task(cursor, project_id)

    role = project["current_user_role"]
    if role not in {"owner", "collaborator"}:
        abort(403)
    if project["is_archived"]:
        flash("Restore this project before creating a task.", "warning")
        return redirect(url_for("project_tasks.task_list", project_id=project_id))

    with connection.cursor() as cursor:
        eligible = has_active_task_tier(cursor, session["user_id"])
    if not eligible:
        flash(
            "Task work is available on Trial and Premium plans. Start a trial or upgrade to create tasks.",
            "warning",
        )
        return redirect(url_for("project_tasks.task_list", project_id=project_id))

    if request.method == "GET":
        return render_template(
            "projects/create_task.html", project=project, form={}, errors=[]
        )

    form, errors = validate_task_form(request.form)
    if errors:
        return (
            render_template(
                "projects/create_task.html", project=project, form=form, errors=errors
            ),
            400,
        )

    try:
        with connection.cursor() as cursor:
            # The membership check above determines eligibility; this insert keeps
            # creator identity on the server rather than trusting form input.
            # The task and optional Metric target are committed together so a
            # failed target validation cannot leave a partial task behind.
            cursor.execute(
                """
                INSERT INTO todo_tasks (
                    project_id, created_by_user_id, title, description, due_date
                )
                VALUES (%s, %s, %s, %s, %s)
                RETURNING task_id
                """,
                (
                    project_id,
                    session["user_id"],
                    form["title"],
                    form["description"] or None,
                    form["due_date"] or None,
                ),
            )
            task_id = cursor.fetchone()[0]
            save_task_target(cursor, task_id, request.form)
        connection.commit()
    except (ValueError, psycopg2.Error) as error:
        connection.rollback()
        message = (
            str(error)
            if isinstance(error, ValueError)
            else "Task could not be saved. No partial task was created."
        )
        return (
            render_template(
                "projects/create_task.html",
                project=project,
                form=dict(request.form),
                errors=[message],
            ),
            400,
        )
    flash("Task created successfully.", "success")
    return redirect(url_for("task_work_sessions.task_work", project_id=project_id))


@bp.route(
    "/projects/<int:project_id>/tasks/<int:task_id>/edit",
    methods=("GET", "POST"),
)
@login_required
def edit_task(project_id, task_id):
    """Edit and assign a task as its creator or the current project Owner."""
    connection = get_db()
    try:
        with connection.cursor() as cursor:
            project = _project_for_task(cursor, project_id)
            task = _task_for_management(
                cursor, project_id, task_id, lock=request.method == "POST"
            )
            if not _can_manage_task(project, task):
                abort(403)

            if task["creator_tier"] not in {"trial", "premium"}:
                connection.rollback()
                flash(
                    "This task is locked because its creator no longer has "
                    "Trial or Premium access.",
                    "warning",
                )
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )

            assignable_members = _assignable_members(cursor, project_id)
            if request.method == "GET":
                form = {
                    "title": task["title"],
                    "description": task["description"] or "",
                    "due_date": (
                        task["due_date"].isoformat() if task["due_date"] else ""
                    ),
                    "assigned_to_user_id": (
                        str(task["assigned_to_user_id"])
                        if task["assigned_to_user_id"] is not None
                        else ""
                    ),
                }
                return render_template(
                    "projects/edit_task.html",
                    project=project,
                    task=task,
                    form=form,
                    errors=[],
                    assignable_members=assignable_members,
                )

            form, assignee_id, errors = _task_edit_form(
                request.form, assignable_members
            )
            if errors:
                connection.rollback()
                return (
                    render_template(
                        "projects/edit_task.html",
                        project=project,
                        task=task,
                        form=form,
                        errors=errors,
                        assignable_members=assignable_members,
                    ),
                    400,
                )

            # Task details, assignment, and optional Metric target are committed
            # together so responsibility and planning data cannot drift apart.
            cursor.execute(
                """
                UPDATE todo_tasks
                SET title = %s,
                    description = %s,
                    due_date = %s,
                    assigned_to_user_id = %s
                WHERE task_id = %s AND project_id = %s AND deleted_at IS NULL
                """,
                (
                    form["title"],
                    form["description"] or None,
                    form["due_date"] or None,
                    assignee_id,
                    task_id,
                    project_id,
                ),
            )
            save_task_target(cursor, task_id, request.form)
        connection.commit()
    except ValueError as error:
        connection.rollback()
        return (
            render_template(
                "projects/edit_task.html",
                project=project,
                task=task,
                form=dict(request.form),
                errors=[str(error)],
                assignable_members=assignable_members,
            ),
            400,
        )
    except psycopg2.Error:
        connection.rollback()
        flash(
            "The task could not be updated. Choose a current project Owner "
            "or Collaborator and try again.",
            "danger",
        )
        return redirect(
            url_for(
                "project_tasks.edit_task",
                project_id=project_id,
                task_id=task_id,
            )
        )

    flash("Task updated successfully.", "success")
    return redirect(url_for("task_work_sessions.task_work", project_id=project_id))


@bp.post("/projects/<int:project_id>/tasks/<int:task_id>/delete")
@login_required
def delete_task(project_id, task_id):
    """Soft-delete a task as its creator or the current project Owner."""
    connection = get_db()
    try:
        with connection.cursor() as cursor:
            project = _project_for_task(cursor, project_id)
            task = _task_for_management(cursor, project_id, task_id, lock=True)
            if not _can_delete_task(project, task):
                abort(403)
            cursor.execute(
                """
                UPDATE todo_tasks
                SET deleted_at = CURRENT_TIMESTAMP
                WHERE task_id = %s AND project_id = %s AND deleted_at IS NULL
                """,
                (task_id, project_id),
            )
        connection.commit()
    except psycopg2.Error:
        connection.rollback()
        flash("The task could not be deleted.", "danger")
        return redirect(url_for("task_work_sessions.task_work", project_id=project_id))

    flash("Task deleted successfully.", "success")
    return redirect(url_for("task_work_sessions.task_work", project_id=project_id))
