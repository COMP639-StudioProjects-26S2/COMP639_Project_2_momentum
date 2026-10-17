"""SCRUM-39: view and update the signed-in user's profile."""

from functools import wraps
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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

from ..db import get_db
from ..rewards import BORDERS
from .auth import EMAIL_PATTERN


bp = Blueprint("profile", __name__)
TIMEZONE_CHOICES = (
    "Pacific/Auckland", "Pacific/Chatham", "Australia/Sydney",
    "Asia/Singapore", "Asia/Kolkata", "Europe/London", "UTC",
    "America/Los_Angeles", "America/New_York",
)


def login_required(view):
    """Require the authenticated session established by the login route."""

    @wraps(view)
    def wrapped_view(**kwargs):
        if session.get("user_id") is None:
            return redirect(url_for("auth.login", next=request.path))
        return view(**kwargs)

    return wrapped_view


def profile_from_row(row):
    """Convert one users-table row into template-friendly profile data."""
    if row is None:
        return None
    return {
        "user_id": row[0],
        "username": row[1],
        "email": row[2],
        "first_name": row[3] or "",
        "last_name": row[4] or "",
        "description": row[5] or "",
        "profile_image_path": row[6],
        "timezone": row[7] if len(row) > 7 and row[7] else "Pacific/Auckland",
        "border": row[8] if len(row) > 8 and row[8] in BORDERS else "default",
    }


def fetch_profile(cursor, user_id):
    """Load the profile belonging to the current authenticated user."""
    cursor.execute(
        """
        SELECT
            user_id,
            username,
            email,
            first_name,
            last_name,
            description,
            profile_image_path,
            timezone,
            (SELECT equipped_border FROM reward_wallets rw WHERE rw.user_id = users.user_id)
        FROM users
        WHERE user_id = %s
        """,
        (user_id,),
    )
    return profile_from_row(cursor.fetchone())


def fetch_earned_achievements(cursor, user_id):
    """Load only permanently unlocked achievements owned by this profile."""
    cursor.execute(
        """
        SELECT ad.name, ad.description, ad.icon_path, ua.unlocked_at
        FROM user_achievements AS ua
        INNER JOIN achievement_definitions AS ad
          ON ad.achievement_id = ua.achievement_id
        WHERE ua.user_id = %s
          AND ua.unlocked_at IS NOT NULL
        ORDER BY ua.unlocked_at DESC, ad.achievement_id DESC
        """,
        (user_id,),
    )
    return [
        {
            "name": row[0],
            "description": row[1],
            "icon_path": row[2],
            "unlocked_at": row[3],
        }
        for row in cursor.fetchall()
    ]


def form_values(form):
    """Return stripped, safely redisplayable values from the profile form."""
    return {
        "email": form.get("email", "").strip(),
        "first_name": form.get("first_name", "").strip(),
        "last_name": form.get("last_name", "").strip(),
        "description": form.get("description", "").strip(),
        "timezone": form.get("timezone", "Pacific/Auckland").strip(),
    }


def validate_profile(values):
    """Validate editable SCRUM-39 text fields."""
    errors = []
    if not values["email"]:
        errors.append("Enter an email address.")
    elif len(values["email"]) > 254 or not EMAIL_PATTERN.fullmatch(values["email"]):
        errors.append("Enter a valid email address.")

    if len(values["first_name"]) > 100:
        errors.append("First name must be 100 characters or fewer.")
    if len(values["last_name"]) > 100:
        errors.append("Last name must be 100 characters or fewer.")
    try:
        ZoneInfo(values["timezone"])
    except (ZoneInfoNotFoundError, ValueError):
        errors.append("Select a valid timezone.")
    return errors


def detect_image_extension(data):
    """Return a safe extension when bytes identify JPEG, PNG, or WebP."""
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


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


def upload_directory():
    """Return the configured private directory for profile-image files."""
    return Path(current_app.config["PROFILE_IMAGE_UPLOAD_DIR"])


def remove_stored_image(filename):
    """Best-effort removal for a server-generated profile-image filename."""
    if not filename or Path(filename).name != filename:
        return
    try:
        (upload_directory() / filename).unlink()
    except FileNotFoundError:
        pass
    except OSError:
        current_app.logger.warning("Could not remove profile image %s", filename)


def render_profile(profile, values, achievements=(), errors=(), status_code=200):
    """Render the profile page consistently for GET and failed POST requests."""
    return (
        render_template(
            "profile/profile.html",
            profile=profile,
            form=values,
            errors=errors,
            maximum_image_mb=current_app.config["PROFILE_IMAGE_MAX_BYTES"] // (1024 * 1024),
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
            upload_directory().mkdir(parents=True, exist_ok=True)
            (upload_directory() / new_image_filename).write_bytes(image_data)
        except OSError:
            remove_stored_image(new_image_filename)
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
        remove_stored_image(new_image_filename)
        return render_profile(
            current_profile,
            values,
            earned_achievements,
            ["That email address is already in use."],
            409,
        )

    if new_image_filename is not None:
        remove_stored_image(current_profile["profile_image_path"])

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
    return send_from_directory(upload_directory(), filename, max_age=0)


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
    remove_stored_image(current_profile["profile_image_path"])
    flash("Your profile image has been removed.", "success")
    return redirect(url_for("profile.profile"))
