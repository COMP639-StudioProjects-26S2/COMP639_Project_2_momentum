"""Project task creation and task-list routes for CMP2-25."""

from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from ..db import get_db
from .projects import accessible_project, login_required


bp = Blueprint("project_tasks", __name__)


def _task_form(source):
    """Normalise the task fields before validation or redisplay."""
    return {
        "title": " ".join(source.get("title", "").split()),
        "description": source.get("description", "").strip(),
        "due_date": source.get("due_date", "").strip(),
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


def _can_create_tasks(cursor, user_id):
    """Return whether the user has an active Trial or Premium entitlement."""
    cursor.execute("SELECT subscription_tier_at(%s)", (user_id,))
    row = cursor.fetchone()
    return bool(row and row[0] in {"trial", "premium"})


@bp.get("/projects/<int:project_id>/tasks")
@login_required
def task_list(project_id):
    """Show Task work, or its plan gate, to every current project member."""
    connection = get_db()
    with connection.cursor() as cursor:
        project = _project_for_task(cursor, project_id)
        task_feature_locked = not _can_create_tasks(cursor, session["user_id"])
        if task_feature_locked:
            return render_template(
                "projects/task_list.html",
                project=project,
                tasks=[],
                task_feature_locked=True,
            )

        cursor.execute(
            """
            SELECT task_id, title, description, status, due_date, created_at
            FROM todo_tasks
            WHERE project_id = %s AND deleted_at IS NULL
            ORDER BY
                CASE status WHEN 'completed' THEN 2 ELSE 1 END,
                due_date NULLS LAST,
                task_id DESC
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
            }
            for row in cursor.fetchall()
        ]

    return render_template(
        "projects/task_list.html",
        project=project,
        tasks=tasks,
        task_feature_locked=False,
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
        eligible = _can_create_tasks(cursor, session["user_id"])
    if not eligible:
        flash(
            "Task work is available on Trial and Premium plans. Start a trial or upgrade to create tasks.",
            "warning",
        )
        return redirect(url_for("project_tasks.task_list", project_id=project_id))

    if request.method == "GET":
        return render_template("projects/create_task.html", project=project, form={}, errors=[])

    form, errors = validate_task_form(request.form)
    if errors:
        return (
            render_template(
                "projects/create_task.html", project=project, form=form, errors=errors
            ),
            400,
        )

    with connection.cursor() as cursor:
        # The membership check above determines eligibility; this insert keeps
        # creator identity on the server rather than trusting form input.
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
        cursor.fetchone()
    connection.commit()

    flash("Task created successfully.", "success")
    return redirect(
        url_for("task_work_sessions.task_work", project_id=project_id)
    )
