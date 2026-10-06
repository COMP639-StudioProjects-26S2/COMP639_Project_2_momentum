"""Personal label management for classifying Time Entries."""

import psycopg2
from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from ..db import get_db
from ..label_values import ACTIVE_LABEL_TIERS
from .projects import login_required


bp = Blueprint("labels", __name__, url_prefix="/labels")


def _has_label_access(cursor, user_id):
    cursor.execute("SELECT subscription_tier_at(%s)", (user_id,))
    row = cursor.fetchone()
    return bool(row) and str(row[0]).lower() in ACTIVE_LABEL_TIERS


def _require_label_access(cursor, user_id):
    if not _has_label_access(cursor, user_id):
        abort(403)


def _label_for_user(cursor, label_id, user_id):
    cursor.execute(
        """
        SELECT label_id, name
        FROM labels
        WHERE label_id = %s AND user_id = %s
        """,
        (label_id, user_id),
    )
    return cursor.fetchone()


def _label_name(source):
    name = source.get("name", "").strip()
    errors = []
    if not name:
        errors.append("Label name is required.")
    elif len(name) > 80:
        errors.append("Label name must be 80 characters or fewer.")
    return name, errors


@bp.get("")
@bp.get("/")
@login_required
def index():
    """Show the user's saved labels even when their subscription has expired."""
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        has_access = _has_label_access(cursor, user_id)
        cursor.execute(
            """
            SELECT l.label_id, l.name, COUNT(tel.time_entry_id) AS entry_count
            FROM labels AS l
            LEFT JOIN time_entry_labels AS tel ON tel.label_id = l.label_id
            WHERE l.user_id = %s
            GROUP BY l.label_id, l.name
            ORDER BY LOWER(l.name), l.label_id
            """,
            (user_id,),
        )
        labels = [
            {"label_id": row[0], "name": row[1], "entry_count": row[2]}
            for row in cursor.fetchall()
        ]
    return render_template("labels/index.html", labels=labels, feature_locked=not has_access)


def _render_form(*, label, form, errors):
    return render_template("labels/form.html", label=label, form=form, errors=errors)


@bp.route("/new", methods=("GET", "POST"))
@login_required
def create():
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        _require_label_access(cursor, user_id)
    form = {"name": ""}
    errors = []
    if request.method == "POST":
        name, errors = _label_name(request.form)
        form["name"] = name
        if not errors:
            try:
                with connection.cursor() as cursor:
                    _require_label_access(cursor, user_id)
                    cursor.execute(
                        "INSERT INTO labels (user_id, name) VALUES (%s, %s)",
                        (user_id, name),
                    )
                connection.commit()
            except psycopg2.IntegrityError:
                connection.rollback()
                errors.append("You already have a label with that name.")
            if not errors:
                flash("Label created.", "success")
                return redirect(url_for("labels.index"))
    return _render_form(label=None, form=form, errors=errors), 400 if errors else 200


@bp.route("/<int:label_id>/edit", methods=("GET", "POST"))
@login_required
def edit(label_id):
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        _require_label_access(cursor, user_id)
        label = _label_for_user(cursor, label_id, user_id)
    if label is None:
        abort(404)
    form = {"name": label[1]}
    errors = []
    if request.method == "POST":
        name, errors = _label_name(request.form)
        form["name"] = name
        if not errors:
            try:
                with connection.cursor() as cursor:
                    _require_label_access(cursor, user_id)
                    cursor.execute(
                        "UPDATE labels SET name = %s WHERE label_id = %s AND user_id = %s",
                        (name, label_id, user_id),
                    )
                connection.commit()
            except psycopg2.IntegrityError:
                connection.rollback()
                errors.append("You already have a label with that name.")
            if not errors:
                flash("Label renamed.", "success")
                return redirect(url_for("labels.index"))
    return _render_form(label=label, form=form, errors=errors), 400 if errors else 200


@bp.post("/<int:label_id>/delete")
@login_required
def delete(label_id):
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        _require_label_access(cursor, user_id)
        cursor.execute(
            "DELETE FROM labels WHERE label_id = %s AND user_id = %s RETURNING label_id",
            (label_id, user_id),
        )
        deleted = cursor.fetchone()
    if deleted is None:
        connection.rollback()
        abort(404)
    connection.commit()
    flash("Label deleted. Your Time Entries remain unchanged.", "success")
    return redirect(url_for("labels.index"))
