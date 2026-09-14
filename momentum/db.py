"""Small raw-psycopg database helper used by feature routes.

The project intentionally uses parameterised SQL rather than an ORM.
"""

import os

import psycopg2
from flask import g


def get_db():
    """Return the current request's PostgreSQL connection."""
    if "db" not in g:
        g.db = psycopg2.connect(
            host=os.environ.get("DATABASE_HOST", "localhost"),
            port=os.environ.get("DATABASE_PORT", "5432"),
            dbname=os.environ.get("DATABASE_NAME"),
            user=os.environ.get("DATABASE_USER"),
            password=os.environ.get("DATABASE_PASSWORD"),
        )
    return g.db


def close_db(_error=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def get_exportable_projects(user_id):
    """
    AC 1 & AC 5: Fetches projects where the user is an 'owner' or 'collaborator'.
    Viewers are strictly excluded from this query.
    """
    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT p.project_id, p.name 
            FROM projects p
            JOIN project_members pm ON p.project_id = pm.project_id
            WHERE pm.user_id = %s AND pm.role IN ('owner', 'collaborator')
            ORDER BY p.name ASC
        """, (user_id,))
        return cursor.fetchall()

def verify_user_projects(user_id, project_ids):
    """
    AC 7 (Security): Checks the database to ensure the user is an owner/collaborator 
    for ALL the project IDs submitted in the form.
    """
    if not project_ids:
        return False
    connection = get_db()
    with connection.cursor() as cursor:
        # We count how many of the submitted project_ids the user actually has access to
        cursor.execute("""
            SELECT COUNT(project_id) FROM project_members
            WHERE user_id = %s 
              AND role IN ('owner', 'collaborator')
              AND project_id = ANY(%s)
        """, (user_id, project_ids))
        
        # If the count matches the length of the submitted list, it's safe!
        valid_count = cursor.fetchone()[0]
        return valid_count == len(set(project_ids))

def get_csv_export_data(user_id, start_date, end_date, project_ids):
    """
    Fetches time entries for the selected projects and dates.
    Calculates duration and JOINs project_members to get the user's specific role.
    """
    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT 
                to_char(te.start_timestamp, 'YYYY-MM-DD HH24:MI:SS') as start_time,
                to_char(te.end_timestamp, 'YYYY-MM-DD HH24:MI:SS') as end_time,
                p.name as project_name,
                te.activity,
                te.description,
                ROUND((EXTRACT(EPOCH FROM (te.end_timestamp - te.start_timestamp)) / 3600.0)::numeric, 2) as duration,
                INITCAP(pm.role::text) as project_role  -- NEW: Grabs role and capitalizes it (e.g., 'Owner')
            FROM time_entries te
            JOIN projects p ON te.project_id = p.project_id
            JOIN project_members pm ON te.project_id = pm.project_id AND te.user_id = pm.user_id
            WHERE te.user_id = %s
              AND te.start_timestamp >= %s
              AND te.start_timestamp < (%s::date + interval '1 day')
              AND te.project_id = ANY(%s)
            ORDER BY te.start_timestamp ASC
        """, (user_id, start_date, end_date, project_ids))
        return cursor.fetchall()