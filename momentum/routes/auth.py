"""Account registration, login, logout, and password-management routes."""

import re

from flask import Blueprint, flash, redirect, render_template, request, url_for, session
from psycopg2 import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from ..db import get_db
from ..rewards import BORDERS
from ..subscription_state import store_subscription_session


bp = Blueprint("auth", __name__)

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_password_strength(password):
    """Return the shared registration/change-password strength error."""
    character_types = sum(
        (
            any(character.islower() for character in password),
            any(character.isupper() for character in password),
            any(character.isdigit() for character in password),
            any(not character.isalnum() for character in password),
        )
    )
    if len(password) < 8 or character_types < 2:
        return [
            "Password must be at least 8 characters and use at least two character types."
        ]
    return []


def validate_registration(form):
    """Return field-independent validation messages for a registration form."""
    username = form.get("username", "").strip()
    email = form.get("email", "").strip()
    password = form.get("password", "")
    confirm_password = form.get("confirm_password", "")
    errors = []

    if not username:
        errors.append("Enter a username.")
    elif len(username) > 50:
        errors.append("Username must be 50 characters or fewer.")

    if not email:
        errors.append("Enter an email address.")
    elif len(email) > 254 or not EMAIL_PATTERN.fullmatch(email):
        errors.append("Enter a valid email address.")

    errors.extend(validate_password_strength(password))

    if password != confirm_password:
        errors.append("The passwords do not match. Enter them again.")

    return errors


def safe_form_values(form):
    """Return values that may safely be redisplayed after validation fails."""
    return {
        "username": form.get("username", "").strip(),
        "email": form.get("email", "").strip(),
        "first_name": form.get("first_name", "").strip(),
        "last_name": form.get("last_name", "").strip(),
    }


@bp.route("/register", methods=("GET", "POST"))
def register():
    if request.method == "GET":
        return render_template("auth/register.html", form={})

    form = safe_form_values(request.form)
    errors = validate_registration(request.form)
    if errors:
        return render_template("auth/register.html", form=form, errors=errors), 400

    connection = get_db()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO users (username, email, password_hash, first_name, last_name)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (
                    form["username"],
                    form["email"],
                    generate_password_hash(request.form["password"]),
                    form["first_name"] or None,
                    form["last_name"] or None,
                ),
            )
        connection.commit()
    except IntegrityError:
        connection.rollback()
        return (
            render_template(
                "auth/register.html",
                form=form,
                errors=["That username or email address is already registered. Use a different one."],
            ),
            409,
        )

    flash("Your account has been created successfully.", "success")
    return redirect(url_for("home"))


@bp.route("/login", methods=("GET", "POST"))
def login():
    """Authenticate a registered user and establish their session."""
    if session.get("user_id") is not None:
        return redirect(url_for("projects.project_list"))

    if request.method == "GET":
        return render_template("auth/login.html", form={})

    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")

    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT u.user_id, u.username, u.password_hash, u.timezone,
                   u.profile_image_path, subscription_tier_at(u.user_id),
                   us.trial_ends_at, us.period_ends_at,
                   latest_achievement.name, latest_achievement.icon_path,
                   us.expiry_reminder_dismissed_for,
                   (SELECT equipped_border FROM reward_wallets rw WHERE rw.user_id = u.user_id)
            FROM users u
            LEFT JOIN user_subscriptions us ON us.user_id = u.user_id
            LEFT JOIN LATERAL (
                SELECT ad.name, ad.icon_path
                FROM user_achievements AS ua
                INNER JOIN achievement_definitions AS ad
                  ON ad.achievement_id = ua.achievement_id
                WHERE ua.user_id = u.user_id
                  AND ua.unlocked_at IS NOT NULL
                ORDER BY ua.unlocked_at DESC, ad.achievement_id DESC
                LIMIT 1
            ) AS latest_achievement ON TRUE
            WHERE u.username = %s
            """,
            (username,),
        )
        user = cursor.fetchone()

    if user and check_password_hash(user[2], password):
        session.clear()
        session["user_id"] = user[0]
        session["username"] = user[1]
        session["timezone"] = user[3] if len(user) > 3 and user[3] else "Pacific/Auckland"
        session["has_profile_image"] = bool(len(user) > 4 and user[4])
        session["profile_border"] = user[11] if len(user) > 11 and user[11] in BORDERS else "default"
        status = user[5] if len(user) > 5 else "free"
        if status == "trial":
            expires_at = user[6] if len(user) > 6 else None
        elif status == "premium":
            expires_at = user[7] if len(user) > 7 else None
        else:
            expires_at = None
        reminder_dismissed_for = user[10] if len(user) > 10 else None
        store_subscription_session(status, expires_at, reminder_dismissed_for)
        if len(user) > 9 and user[8] and user[9]:
            session["recent_achievement"] = {
                "name": user[8],
                "icon_path": user[9],
            }
        flash("Successfully logged in!", "success")
        return redirect(url_for("projects.project_list"))

    return (
        render_template(
            "auth/login.html",
            form={"username": username},
            errors=["Invalid username or password. Please try again."],
        ),
        401,
    )


@bp.route("/change-password", methods=("GET", "POST"))
def change_password():
    """Allow the signed-in user to replace their password for SCRUM-40."""
    user_id = session.get("user_id")
    if user_id is None:
        return redirect(url_for("auth.login", next=request.path))

    if request.method == "GET":
        return render_template("auth/change_password.html", errors=[])

    current_password = request.form.get("current_password", "")
    new_password = request.form.get("new_password", "")
    confirm_password = request.form.get("confirm_password", "")
    errors = []

    if not current_password:
        errors.append("Enter your current password.")
    if not new_password:
        errors.append("Enter a new password.")
    else:
        errors.extend(validate_password_strength(new_password))
    if not confirm_password:
        errors.append("Confirm your new password.")
    elif new_password != confirm_password:
        errors.append("The new passwords do not match. Enter them again.")

    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT password_hash FROM users WHERE user_id = %s",
            (user_id,),
        )
        user = cursor.fetchone()

    if user is None:
        session.clear()
        flash("Your account could not be found. Log in again.", "warning")
        return redirect(url_for("auth.login"))

    current_password_is_valid = bool(
        current_password and check_password_hash(user[0], current_password)
    )
    if current_password and not current_password_is_valid:
        errors.append("The current password is incorrect.")
    if (
        current_password_is_valid
        and new_password
        and check_password_hash(user[0], new_password)
    ):
        errors.append("Choose a new password that is different from your current password.")

    if errors:
        return render_template("auth/change_password.html", errors=errors), 400

    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE users SET password_hash = %s WHERE user_id = %s",
            (generate_password_hash(new_password), user_id),
        )
    connection.commit()
    flash("Your password has been changed successfully.", "success")
    return redirect(url_for("profile.profile"))


@bp.route('/logout')
def logout():
    """Logs out the current user and clears session data."""
    # AC 2: Clear session so user becomes a visitor
    session.clear()
    flash("You have been logged out.", "success")
    
    # AC 2: Return to homepage as a visitor
    return redirect(url_for('home'))

@bp.after_app_request
def add_no_cache_headers(response):
    """
    Fulfills AC 3: Forces browsers NOT to cache pages locally.
    This prevents users from seeing protected pages when clicking the 'Back' button after logging out.
    """
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, post-check=0, pre-check=0, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '-1'
    return response
