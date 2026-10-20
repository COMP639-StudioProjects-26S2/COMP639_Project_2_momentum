"""CMP2-13 administrator management for achievement definitions."""

import re
from decimal import Decimal, InvalidOperation
from functools import wraps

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

from ..achievements import ACHIEVEMENT_METRICS
from ..db import get_db

bp = Blueprint("achievement_definitions", __name__, url_prefix="/admin/achievements")


def admin_required(view):
    """Require a signed-in account whose current database record is an admin."""

    @wraps(view)
    def wrapped_view(**kwargs):
        user_id = session.get("user_id")
        if user_id is None:
            return redirect(url_for("auth.login", next=request.path))

        connection = get_db()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT is_admin FROM users WHERE user_id = %s",
                (user_id,),
            )
            row = cursor.fetchone()
        if row is None or not row[0]:
            abort(403)
        return view(**kwargs)

    return wrapped_view


def achievement_from_row(row):
    """Convert the database row used by management pages into named fields."""

    return {
        "achievement_id": row[0],
        "code": row[1],
        "name": row[2],
        "description": row[3],
        "icon_path": row[4],
        "trigger_type": row[5],
        "target_value": row[6],
        "points": row[7],
        "is_active": row[8],
    }


def validate_achievement_form(form):
    """Return normalized definition values and user-facing validation errors."""

    values = {
        "name": form.get("name", "").strip(),
        "description": form.get("description", "").strip(),
        "icon_path": form.get("icon_path", "").strip(),
        "trigger_type": form.get("trigger_type", "").strip().lower(),
        "target_value": form.get("target_value", "").strip(),
        "points": form.get("points", "0").strip(),
    }
    errors = []

    required_labels = {
        "name": "Name",
        "description": "Description",
        "icon_path": "Icon",
        "trigger_type": "Trigger",
        "target_value": "Target",
    }
    for field, label in required_labels.items():
        if not values[field]:
            errors.append(f"{label} is required.")

    if len(values["name"]) > 120:
        errors.append("Name must be 120 characters or fewer.")
    if len(values["icon_path"]) > 500:
        errors.append("Icon path must be 500 characters or fewer.")
    if values["trigger_type"] and values["trigger_type"] not in ACHIEVEMENT_METRICS:
        errors.append("Select a supported achievement metric.")

    try:
        target = Decimal(values["target_value"])
        if target <= 0:
            raise InvalidOperation
        values["target_value"] = target
    except (InvalidOperation, ValueError):
        if values["target_value"]:
            errors.append("Target must be a number greater than zero.")

    try:
        points = int(values["points"] or "0")
        if points < 0:
            raise ValueError
        values["points"] = points
    except ValueError:
        errors.append("Points must be a whole number of zero or more.")

    return values, errors


def code_from_name(name):
    """Create a stable machine-readable code for a new definition."""

    code = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return (code or "achievement")[:50].rstrip("_")


def unique_code(cursor, name):
    """Find an unused code without exposing code as another form field."""

    base = code_from_name(name)
    candidate = base
    suffix = 2
    while True:
        cursor.execute(
            "SELECT 1 FROM achievement_definitions WHERE LOWER(code) = LOWER(%s)",
            (candidate,),
        )
        if cursor.fetchone() is None:
            return candidate
        suffix_text = f"_{suffix}"
        candidate = f"{base[: 50 - len(suffix_text)].rstrip('_')}{suffix_text}"
        suffix += 1


@bp.get("")
@bp.get("/")
@admin_required
def index():
    """List active and inactive definitions for administrators."""

    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT achievement_id, code, name, description, icon_path,
                   trigger_type, target_value, points, is_active
            FROM achievement_definitions
            ORDER BY is_active DESC, LOWER(name), achievement_id
            """
        )
        achievements = [achievement_from_row(row) for row in cursor.fetchall()]
    return render_template(
        "achievements/admin_list.html",
        achievements=achievements,
    )


@bp.route("/new", methods=("GET", "POST"))
@admin_required
def create():
    """Create a validated achievement definition."""

    form = {}
    errors = []
    if request.method == "POST":
        form, errors = validate_achievement_form(request.form)
        if not errors:
            connection = get_db()
            try:
                with connection.cursor() as cursor:
                    code = unique_code(cursor, form["name"])
                    cursor.execute(
                        """
                        INSERT INTO achievement_definitions
                            (code, name, description, icon_path, trigger_type,
                             target_value, points)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        RETURNING achievement_id
                        """,
                        (
                            code,
                            form["name"],
                            form["description"],
                            form["icon_path"],
                            form["trigger_type"],
                            form["target_value"],
                            form["points"],
                        ),
                    )
                    cursor.fetchone()
                connection.commit()
            except psycopg2.IntegrityError:
                connection.rollback()
                errors.append("An achievement with that name already exists.")
            else:
                flash("Achievement created.", "success")
                return redirect(url_for("achievement_definitions.index"))

    return render_template(
        "achievements/admin_form.html",
        form=form,
        errors=errors,
        achievement=None,
        achievement_metrics=ACHIEVEMENT_METRICS,
    ), 400 if errors else 200


def fetch_achievement(cursor, achievement_id):
    cursor.execute(
        """
        SELECT achievement_id, code, name, description, icon_path,
               trigger_type, target_value, points, is_active
        FROM achievement_definitions
        WHERE achievement_id = %s
        """,
        (achievement_id,),
    )
    row = cursor.fetchone()
    return achievement_from_row(row) if row is not None else None


@bp.route("/<int:achievement_id>/edit", methods=("GET", "POST"))
@admin_required
def edit(achievement_id):
    """Edit the configurable fields while keeping the machine code stable."""

    connection = get_db()
    with connection.cursor() as cursor:
        achievement = fetch_achievement(cursor, achievement_id)
    if achievement is None:
        abort(404)

    form = achievement.copy()
    errors = []
    if request.method == "POST":
        form, errors = validate_achievement_form(request.form)
        if not errors:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        UPDATE achievement_definitions
                        SET name = %s, description = %s, icon_path = %s,
                            trigger_type = %s, target_value = %s, points = %s
                        WHERE achievement_id = %s
                        """,
                        (
                            form["name"],
                            form["description"],
                            form["icon_path"],
                            form["trigger_type"],
                            form["target_value"],
                            form["points"],
                            achievement_id,
                        ),
                    )
                    if cursor.rowcount != 1:
                        abort(404)
                connection.commit()
            except psycopg2.IntegrityError:
                connection.rollback()
                errors.append("An achievement with that name already exists.")
            else:
                flash("Achievement updated.", "success")
                return redirect(url_for("achievement_definitions.index"))

    return render_template(
        "achievements/admin_form.html",
        form=form,
        errors=errors,
        achievement=achievement,
        achievement_metrics=ACHIEVEMENT_METRICS,
    ), 400 if errors else 200


@bp.post("/<int:achievement_id>/status")
@admin_required
def set_status(achievement_id):
    """Deactivate or reactivate without deleting historical definitions."""

    is_active = request.form.get("action") == "activate"
    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            UPDATE achievement_definitions
            SET is_active = %s
            WHERE achievement_id = %s
            """,
            (is_active, achievement_id),
        )
        if cursor.rowcount != 1:
            abort(404)
    connection.commit()
    flash(
        "Achievement activated." if is_active else "Achievement deactivated.",
        "success",
    )
    return redirect(url_for("achievement_definitions.index"))
