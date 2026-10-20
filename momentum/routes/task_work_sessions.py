"""CMP2-27/28 routes for timing task work across one or more sessions."""

from datetime import datetime, timezone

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

from ..achievements import award_achievements, queue_achievement_notifications
from ..auth import login_required
from ..db import get_db
from ..metrics import save_actual
from ..project_access import accessible_project
from ..services.tasks import task_is_overdue
from ..subscription_state import has_premium_access
from ..time_entry_validation import has_overlapping_time_entry
from ..timezones import user_time_zone

bp = Blueprint("task_work_sessions", __name__)
ACTION_ROLES = {"owner", "collaborator"}
ACTIVE_TASK_TIERS = {"trial", "premium"}


def account_can_use_task_work():
    """Return whether the signed-in account may perform task actions."""
    return session.get("subscription_status", "free") in ACTIVE_TASK_TIERS


def current_utc_time():
    """Return a timezone-aware timestamp that PostgreSQL can store safely."""
    return datetime.now(timezone.utc)


def display_timestamp(value):
    """Format a stored timestamp in the signed-in user's timezone."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(user_time_zone()).strftime("%d %b %Y, %H:%M")


def display_duration(value):
    """Return a compact duration for cumulative task time."""
    total_seconds = max(0, int(value or 0))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m"
    return f"{seconds}s"


def _project_for_task(cursor, project_id):
    """Load an accessible project without trusting a submitted role."""
    project = accessible_project(cursor, project_id)
    if project is None:
        abort(403)
    return project


def _task_for_update(cursor, project_id, task_id):
    """Lock and return one visible task plus its creator's effective tier."""
    cursor.execute(
        """
        SELECT
            task_id,
            project_id,
            title,
            description,
            status,
            deleted_at,
            subscription_tier_at(created_by_user_id)
        FROM todo_tasks
        WHERE task_id = %s AND project_id = %s AND deleted_at IS NULL
        FOR UPDATE
        """,
        (task_id, project_id),
    )
    row = cursor.fetchone()
    if row is None:
        abort(404)
    return {
        "task_id": row[0],
        "project_id": row[1],
        "title": row[2],
        "description": row[3],
        "status": row[4],
        "deleted_at": row[5],
        "creator_tier": row[6],
    }


def _open_sessions_for_start(cursor, task_id, user_id):
    """Lock open sessions that conflict with this task or acting member."""
    cursor.execute(
        """
        SELECT session_id, task_id, user_id, started_at
        FROM todo_task_sessions
        WHERE ended_at IS NULL AND (task_id = %s OR user_id = %s)
        ORDER BY CASE WHEN task_id = %s THEN 0 ELSE 1 END, session_id
        FOR UPDATE
        """,
        (task_id, user_id, task_id),
    )
    return [
        {
            "session_id": row[0],
            "task_id": row[1],
            "user_id": row[2],
            "started_at": row[3],
        }
        for row in cursor.fetchall()
    ]


def _open_session_for_update(cursor, task_id):
    """Lock the only open timing session for a task, if one exists."""
    cursor.execute(
        """
        SELECT session_id, task_id, user_id, started_at
        FROM todo_task_sessions
        WHERE task_id = %s AND ended_at IS NULL
        FOR UPDATE
        """,
        (task_id,),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return {
        "session_id": row[0],
        "task_id": row[1],
        "user_id": row[2],
        "started_at": row[3],
    }


def _task_has_recorded_session(cursor, task_id):
    """Return whether a prior task session already produced a time entry."""
    cursor.execute(
        """
        SELECT EXISTS (
            SELECT 1
            FROM time_entries
            WHERE todo_task_id = %s
        )
        """,
        (task_id,),
    )
    return bool(cursor.fetchone()[0])


def _close_current_session(connection, cursor, project_id, task):
    """Close the actor's open session and create its linked time entry.

    The caller owns the surrounding transaction and decides whether the task
    stays In Progress (Pause) or becomes Completed (Complete).
    """
    active_session = _open_session_for_update(cursor, task["task_id"])
    if active_session is None:
        return None, ("Start or resume this task before ending a session.", "warning")
    if active_session["user_id"] != session["user_id"]:
        return None, (
            "Only the member who started this session can end it.",
            "danger",
        )

    ended_at = current_utc_time()
    if ended_at <= active_session["started_at"]:
        return None, (
            "The task session must run for some time before it can end.",
            "warning",
        )

    if has_overlapping_time_entry(
        connection,
        user_id=session["user_id"],
        start_timestamp=active_session["started_at"],
        end_timestamp=ended_at,
    ):
        return None, (
            "This work period overlaps another one of your time entries. "
            "The task remains in progress.",
            "danger",
        )

    # The time entry and session closure share the caller's transaction. If
    # either statement fails, neither a recorded entry nor a closed timer remains.
    cursor.execute(
        """
        INSERT INTO time_entries (
            project_id,
            user_id,
            start_timestamp,
            end_timestamp,
            activity,
            description,
            todo_task_id
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING time_entry_id
        """,
        (
            project_id,
            session["user_id"],
            active_session["started_at"],
            ended_at,
            task["title"],
            task["description"],
            task["task_id"],
        ),
    )
    time_entry_id = cursor.fetchone()[0]
    cursor.execute(
        """
        UPDATE todo_task_sessions
        SET ended_at = %s, time_entry_id = %s
        WHERE session_id = %s AND ended_at IS NULL
        """,
        (ended_at, time_entry_id, active_session["session_id"]),
    )
    return {"ended_at": ended_at, "time_entry_id": time_entry_id}, None


def _database_message(error):
    """Translate expected database protections without exposing SQL details."""
    message = str(error).lower()
    if "overlap" in message:
        return "This work period overlaps another one of your time entries."
    if "subscription" in message or "trial or premium" in message:
        return "The task creator needs an active Trial or Premium subscription."
    if "open" in message or "unique" in message:
        return "This task or member already has an active work session."
    return "The task could not be updated. No time entry was created."


@bp.get("/projects/<int:project_id>/task-work")
@login_required
def task_work(project_id):
    """Show project tasks with their current and completed work sessions."""
    connection = get_db()
    with connection.cursor() as cursor:
        project = _project_for_task(cursor, project_id)
        can_manage_tasks = (
            project["current_user_role"] in ACTION_ROLES and not project["is_archived"]
        )
        can_create_task = can_manage_tasks and has_premium_access(
            cursor, session["user_id"]
        )
        cursor.execute(
            """
            SELECT
                task.task_id,
                task.title,
                task.description,
                task.status,
                task.due_date,
                task.completed_at,
                creator.username,
                assignee.username,
                open_work.session_id,
                open_work.user_id,
                timer_user.username,
                open_work.started_at,
                latest_entry.time_entry_id,
                latest_entry.user_id,
                latest_entry.start_timestamp,
                latest_entry.end_timestamp,
                subscription_tier_at(task.created_by_user_id),
                tracked.session_count,
                tracked.total_seconds,
                task.created_by_user_id,
                task.assigned_to_user_id,
                target.metric_id,
                target.target_value,
                target.estimate_user_id,
                target.history_mode,
                target_metric.name,
                target_metric.unit
            FROM todo_tasks AS task
            INNER JOIN users AS creator
                ON creator.user_id = task.created_by_user_id
            LEFT JOIN users AS assignee
                ON assignee.user_id = task.assigned_to_user_id
            LEFT JOIN todo_task_metric_targets AS target
                ON target.task_id = task.task_id
            LEFT JOIN metric_definitions AS target_metric
                ON target_metric.metric_id = target.metric_id
            LEFT JOIN LATERAL (
                SELECT session_id, user_id, started_at
                FROM todo_task_sessions
                WHERE task_id = task.task_id AND ended_at IS NULL
                ORDER BY session_id DESC
                LIMIT 1
            ) AS open_work ON TRUE
            LEFT JOIN users AS timer_user
                ON timer_user.user_id = open_work.user_id
            LEFT JOIN LATERAL (
                SELECT time_entry_id, user_id, start_timestamp, end_timestamp
                FROM time_entries
                WHERE todo_task_id = task.task_id
                ORDER BY end_timestamp DESC, time_entry_id DESC
                LIMIT 1
            ) AS latest_entry ON TRUE
            LEFT JOIN LATERAL (
                SELECT
                    COUNT(*)::INTEGER AS session_count,
                    COALESCE(
                        SUM(EXTRACT(EPOCH FROM (end_timestamp - start_timestamp))),
                        0
                    ) AS total_seconds
                FROM time_entries
                WHERE todo_task_id = task.task_id
            ) AS tracked ON TRUE
            WHERE task.project_id = %s AND task.deleted_at IS NULL
            ORDER BY
                CASE task.status
                    WHEN 'in_progress' THEN 1
                    WHEN 'pending' THEN 2
                    ELSE 3
                END,
                task.due_date NULLS LAST,
                task.task_id DESC
            """,
            (project_id,),
        )
        tasks = []
        for row in cursor.fetchall():
            tasks.append(
                {
                    "task_id": row[0],
                    "title": row[1],
                    "description": row[2],
                    "status": row[3],
                    "due_date": row[4],
                    "completed_at": display_timestamp(row[5]),
                    "creator": row[6],
                    "assignee": row[7],
                    "open_session_id": row[8],
                    "open_user_id": row[9],
                    "open_username": row[10],
                    "started_at": display_timestamp(row[11]),
                    "started_at_iso": row[11].isoformat() if row[11] else None,
                    "time_entry_id": row[12],
                    "time_entry_user_id": row[13],
                    "entry_started_at": display_timestamp(row[14]),
                    "entry_ended_at": display_timestamp(row[15]),
                    "creator_tier": row[16],
                    "session_count": row[17],
                    "tracked_duration": display_duration(row[18]),
                    "created_by_user_id": row[19] if len(row) > 19 else None,
                    "assigned_to_user_id": row[20] if len(row) > 20 else None,
                    "metric_target": (
                        {
                            "metric_id": row[21],
                            "target_value": row[22],
                            "estimate_user_id": row[23],
                            "history_mode": row[24],
                            "metric_name": row[25],
                            "unit": row[26],
                        }
                        if len(row) > 21 and row[21] is not None
                        else None
                    ),
                }
            )

    today = datetime.now(user_time_zone()).date()
    for task in tasks:
        task["is_overdue"] = task_is_overdue(task, today)
        task["can_manage"] = can_manage_tasks and (
            project["current_user_role"] == "owner"
            or task["created_by_user_id"] == session["user_id"]
        )
        task["can_edit"] = (
            task["can_manage"] and task["creator_tier"] in ACTIVE_TASK_TIERS
        )
        task["is_locked"] = task["creator_tier"] not in ACTIVE_TASK_TIERS
        task["can_delete"] = (task["is_locked"] or can_manage_tasks) and (
            project["current_user_role"] == "owner"
            or task["created_by_user_id"] == session["user_id"]
        )

    return render_template(
        "projects/task_work.html",
        project=project,
        tasks=tasks,
        account_tier=session.get("subscription_status", "free"),
        can_act=can_manage_tasks,
        can_create_task=can_create_task,
    )


def _begin_task_session(project_id, task_id, *, resume=False):
    """Start or resume one timezone-aware session for an actionable task."""
    connection = get_db()
    try:
        with connection.cursor() as cursor:
            project = _project_for_task(cursor, project_id)
            if project["current_user_role"] not in ACTION_ROLES:
                abort(403)
            if not account_can_use_task_work():
                connection.rollback()
                flash(
                    "Task work is locked for Free accounts. Start a Free Trial "
                    "or choose Premium to continue.",
                    "warning",
                )
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )
            if project["is_archived"]:
                connection.rollback()
                flash("Restore this project before starting task work.", "warning")
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )

            task = _task_for_update(cursor, project_id, task_id)
            if task["status"] == "completed":
                connection.rollback()
                flash("This task is already completed.", "info")
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )
            if task["creator_tier"] not in ACTIVE_TASK_TIERS:
                connection.rollback()
                flash(
                    "An active Trial or Premium subscription is required to work on this task.",
                    "warning",
                )
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )

            if resume and (
                task["status"] != "in_progress"
                or not _task_has_recorded_session(cursor, task_id)
            ):
                connection.rollback()
                flash(
                    "This task has no paused session to resume. Start it first.",
                    "warning",
                )
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )

            open_sessions = _open_sessions_for_start(
                cursor, task_id, session["user_id"]
            )
            if open_sessions:
                connection.rollback()
                task_session = next(
                    (item for item in open_sessions if item["task_id"] == task_id),
                    None,
                )
                if task_session and task_session["user_id"] == session["user_id"]:
                    flash("You already started this task.", "info")
                elif task_session:
                    flash("Another member is already working on this task.", "warning")
                else:
                    flash(
                        "Complete your current task before starting another one.",
                        "warning",
                    )
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )

            started_at = current_utc_time()
            cursor.execute(
                """
                INSERT INTO todo_task_sessions (task_id, user_id, started_at)
                VALUES (%s, %s, %s)
                """,
                (task_id, session["user_id"], started_at),
            )
            cursor.execute(
                """
                UPDATE todo_tasks
                SET status = 'in_progress', completed_at = NULL
                WHERE task_id = %s AND project_id = %s
                """,
                (task_id, project_id),
            )
        connection.commit()
    except psycopg2.Error as error:
        connection.rollback()
        flash(_database_message(error), "danger")
        return redirect(url_for("task_work_sessions.task_work", project_id=project_id))

    verb = "resumed" if resume else "started"
    flash(f"Task {verb}. The timer is now running.", "success")
    return redirect(url_for("task_work_sessions.task_work", project_id=project_id))


@bp.post("/projects/<int:project_id>/tasks/<int:task_id>/start")
@login_required
def start_task(project_id, task_id):
    """Start the first work session for a task."""
    return _begin_task_session(project_id, task_id)


@bp.post("/projects/<int:project_id>/tasks/<int:task_id>/resume")
@login_required
def resume_task(project_id, task_id):
    """Start another session after at least one recorded task session."""
    return _begin_task_session(project_id, task_id, resume=True)


@bp.post("/projects/<int:project_id>/tasks/<int:task_id>/pause")
@login_required
def pause_task(project_id, task_id):
    """Atomically record the current session and leave the task In Progress."""
    connection = get_db()
    achievements = []
    try:
        with connection.cursor() as cursor:
            project = _project_for_task(cursor, project_id)
            if project["current_user_role"] not in ACTION_ROLES:
                abort(403)
            if not account_can_use_task_work():
                connection.rollback()
                flash(
                    "Task work is locked for Free accounts. Start a Free Trial "
                    "or choose Premium to continue.",
                    "warning",
                )
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )
            if project["is_archived"]:
                connection.rollback()
                flash("Restore this project before pausing task work.", "warning")
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )

            task = _task_for_update(cursor, project_id, task_id)
            if task["status"] == "completed":
                connection.rollback()
                flash("This task is already completed.", "info")
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )
            if task["creator_tier"] not in ACTIVE_TASK_TIERS:
                connection.rollback()
                flash(
                    "An active Trial or Premium subscription is required to pause this task.",
                    "warning",
                )
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )

            result, error = _close_current_session(connection, cursor, project_id, task)
            if error:
                connection.rollback()
                flash(*error)
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )

        achievements = award_achievements(
            connection,
            session["user_id"],
            "completed_time_entries",
            project_id=project_id,
        )
        connection.commit()
    except psycopg2.Error as error:
        connection.rollback()
        flash(_database_message(error), "danger")
        return redirect(url_for("task_work_sessions.task_work", project_id=project_id))
    except Exception:
        connection.rollback()
        raise

    flash("Task paused. This session was saved as a time entry.", "success")
    queue_achievement_notifications(achievements)
    return redirect(url_for("task_work_sessions.task_work", project_id=project_id))


@bp.post("/projects/<int:project_id>/tasks/<int:task_id>/complete")
@login_required
def complete_task(project_id, task_id):
    """Atomically close a session, create its time entry, and complete the task."""
    connection = get_db()
    achievements = []
    try:
        with connection.cursor() as cursor:
            project = _project_for_task(cursor, project_id)
            if project["current_user_role"] not in ACTION_ROLES:
                abort(403)
            if not account_can_use_task_work():
                connection.rollback()
                flash(
                    "Task work is locked for Free accounts. Start a Free Trial "
                    "or choose Premium to continue.",
                    "warning",
                )
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )
            if project["is_archived"]:
                connection.rollback()
                flash("Restore this project before completing task work.", "warning")
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )

            task = _task_for_update(cursor, project_id, task_id)
            if task["status"] == "completed":
                connection.rollback()
                flash(
                    "This task is already completed. No duplicate time entry was created.",
                    "info",
                )
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )
            if task["creator_tier"] not in ACTIVE_TASK_TIERS:
                connection.rollback()
                flash(
                    "An active Trial or Premium subscription is required to complete this task.",
                    "warning",
                )
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )

            result, error = _close_current_session(connection, cursor, project_id, task)
            if error:
                connection.rollback()
                flash(*error)
                return redirect(
                    url_for("task_work_sessions.task_work", project_id=project_id)
                )

            # A planned target is not an actual result. Save a value only when
            # the member explicitly provides it during completion, in the same
            # transaction as the generated Time Entry and task state change.
            save_actual(cursor, result["time_entry_id"], request.form)

            cursor.execute(
                """
                UPDATE todo_tasks
                SET status = 'completed', completed_at = %s
                WHERE task_id = %s AND project_id = %s
                """,
                (result["ended_at"], task_id, project_id),
            )

        achievements = award_achievements(
            connection,
            session["user_id"],
            "completed_time_entries",
            project_id=project_id,
        )
        connection.commit()
    except ValueError as error:
        connection.rollback()
        flash(str(error), "danger")
        return redirect(url_for("task_work_sessions.task_work", project_id=project_id))
    except psycopg2.Error as error:
        connection.rollback()
        flash(_database_message(error), "danger")
        return redirect(url_for("task_work_sessions.task_work", project_id=project_id))
    except Exception:
        connection.rollback()
        raise

    flash("Task completed and its elapsed time was saved.", "success")
    queue_achievement_notifications(achievements)
    return redirect(url_for("task_work_sessions.task_work", project_id=project_id))
