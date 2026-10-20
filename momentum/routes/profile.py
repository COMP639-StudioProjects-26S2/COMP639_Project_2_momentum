"""SCRUM-39: view and update the signed-in user's profile."""

from pathlib import Path
from uuid import uuid4

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from psycopg2 import IntegrityError

from ..auth import login_required
from ..db import get_db
from ..image_uploads import detect_image_extension, image_directory, remove_stored_image
from ..repositories.profiles import fetch_earned_achievements, fetch_profile
from ..services.profile_validation import form_values, validate_profile

bp = Blueprint("profile", __name__)
TIMEZONE_CHOICES = (
    "Pacific/Auckland",
    "Pacific/Chatham",
    "Australia/Sydney",
    "Asia/Singapore",
    "Asia/Kolkata",
    "Europe/London",
    "UTC",
    "America/Los_Angeles",
    "America/New_York",
)


def validate_uploaded_image(upload):
    """Read and validate an optional profile image without trusting its name."""
    if upload is None or not upload.filename:
        return None, None, []

    maximum_bytes = current_app.config["PROFILE_IMAGE_MAX_BYTES"]
    data = upload.stream.read(maximum_bytes + 1)
    if len(data) > maximum_bytes:
        return None, None, ["Profile image must be 5 MB or smaller."]

    extension = detect_image_extension(data)
    if extension is None:
        return None, None, ["Choose a valid JPEG, PNG, or WebP image."]
    return data, extension, []


def render_profile(profile, values, achievements=(), errors=(), status_code=200):
    """Render the profile page consistently for GET and failed POST requests."""
    return (
        render_template(
            "profile/profile.html",
            profile=profile,
            form=values,
            errors=errors,
            maximum_image_mb=current_app.config["PROFILE_IMAGE_MAX_BYTES"]
            // (1024 * 1024),
            timezone_choices=TIMEZONE_CHOICES,
            achievements=achievements,
        ),
        status_code,
    )


@bp.route("/profile", methods=("GET", "POST"))
@login_required
def profile():
    """Display and update the current user's SCRUM-39 profile."""
    user_id = session["user_id"]
    connection = get_db()
    with connection.cursor() as cursor:
        current_profile = fetch_profile(cursor, user_id)
        earned_achievements = (
            fetch_earned_achievements(cursor, user_id)
            if current_profile is not None
            else []
        )

    if current_profile is None:
        session.clear()
        flash("Your account could not be found. Log in again.", "warning")
        return redirect(url_for("auth.login"))

    # Keep the shared header in sync with the profile loaded from the database.
    session["has_profile_image"] = bool(current_profile["profile_image_path"])
    session["profile_border"] = current_profile["border"]

    if request.method == "GET":
        return render_profile(
            current_profile,
            {
                "email": current_profile["email"],
                "first_name": current_profile["first_name"],
                "last_name": current_profile["last_name"],
                "description": current_profile["description"],
                "timezone": current_profile["timezone"],
            },
            earned_achievements,
        )

    values = form_values(request.form)
    errors = validate_profile(values)

    if not errors:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT user_id
                FROM users
                WHERE LOWER(email) = LOWER(%s) AND user_id <> %s
                """,
                (values["email"], user_id),
            )
            if cursor.fetchone() is not None:
                errors.append("That email address is already in use.")

    image_data, image_extension, image_errors = validate_uploaded_image(
        request.files.get("profile_image")
    )
    errors.extend(image_errors)
    if errors:
        status_code = 409 if any("already in use" in error for error in errors) else 400
        return render_profile(
            current_profile, values, earned_achievements, errors, status_code
        )

    new_image_filename = None
    if image_data is not None:
        new_image_filename = f"{uuid4().hex}{image_extension}"
        try:
            image_directory("profile").mkdir(parents=True, exist_ok=True)
            (image_directory("profile") / new_image_filename).write_bytes(image_data)
        except OSError:
            remove_stored_image(new_image_filename, "profile")
            return render_profile(
                current_profile,
                values,
                earned_achievements,
                ["The profile image could not be saved. Try again."],
                500,
            )

    stored_image = new_image_filename or current_profile["profile_image_path"]
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE users
                SET email = %s,
                    first_name = %s,
                    last_name = %s,
                    description = %s,
                    profile_image_path = %s
                WHERE user_id = %s
                """,
                (
                    values["email"],
                    values["first_name"] or None,
                    values["last_name"] or None,
                    values["description"] or None,
                    stored_image,
                    user_id,
                ),
            )
            cursor.execute(
                "UPDATE users SET timezone = %s WHERE user_id = %s",
                (values["timezone"], user_id),
            )
        connection.commit()
        session["timezone"] = values["timezone"]
        session["has_profile_image"] = bool(stored_image)
    except IntegrityError:
        connection.rollback()
        remove_stored_image(new_image_filename, "profile")
        return render_profile(
            current_profile,
            values,
            earned_achievements,
            ["That email address is already in use."],
            409,
        )

    if new_image_filename is not None:
        remove_stored_image(current_profile["profile_image_path"], "profile")

    flash("Your profile has been updated.", "success")
    return redirect(url_for("profile.profile"))


@bp.get("/profile/image")
@login_required
def profile_image():
    """Serve only the signed-in user's current profile image."""
    connection = get_db()
    with connection.cursor() as cursor:
        current_profile = fetch_profile(cursor, session["user_id"])

    if current_profile is None or not current_profile["profile_image_path"]:
        abort(404)
    filename = current_profile["profile_image_path"]
    if Path(filename).name != filename:
        abort(404)
    return send_from_directory(image_directory("profile"), filename, max_age=0)


@bp.post("/profile/image/delete")
@login_required
def delete_profile_image():
    """Remove the current user's stored image without changing other fields."""
    connection = get_db()
    with connection.cursor() as cursor:
        current_profile = fetch_profile(cursor, session["user_id"])
        if current_profile is None:
            abort(404)
        if not current_profile["profile_image_path"]:
            flash("Your profile does not currently have an image.", "info")
            return redirect(url_for("profile.profile"))
        cursor.execute(
            "UPDATE users SET profile_image_path = NULL WHERE user_id = %s",
            (session["user_id"],),
        )
    connection.commit()
    session["has_profile_image"] = False
    remove_stored_image(current_profile["profile_image_path"], "profile")
    flash("Your profile image has been removed.", "success")
    return redirect(url_for("profile.profile"))
