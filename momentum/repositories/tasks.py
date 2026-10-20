"""Task management and eligible-assignee queries using a caller-owned cursor."""

from flask import abort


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
