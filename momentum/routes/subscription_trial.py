"""CMP2-4 one-month Premium trial flow."""

import psycopg2
from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    session,
    url_for,
)

from ..auth import login_required
from ..db import get_db
from ..subscription_state import store_subscription_session

bp = Blueprint("subscription_trial", __name__, url_prefix="/subscription")


def fetch_subscription_state(cursor, user_id):
    """Return the stored subscription and its effective tier at the current time."""
    cursor.execute(
        """
        SELECT subscription_tier_at(%s), status, trial_used,
               trial_started_at, trial_ends_at
        FROM user_subscriptions
        WHERE user_id = %s
        """,
        (user_id, user_id),
    )
    row = cursor.fetchone()
    if row is None:
        return {
            "effective_tier": "free",
            "stored_status": None,
            "trial_used": False,
            "trial_started_at": None,
            "trial_ends_at": None,
        }
    return {
        "effective_tier": row[0],
        "stored_status": row[1],
        "trial_used": row[2],
        "trial_started_at": row[3],
        "trial_ends_at": row[4],
    }


def trial_eligibility(state):
    """Describe whether the account may start its one lifetime free trial."""
    if state["effective_tier"] == "trial":
        return "active"
    if state["effective_tier"] == "premium":
        return "premium"
    if state["trial_used"]:
        return "used"
    return "eligible"


def current_subscription_state(user_id):
    connection = get_db()
    with connection.cursor() as cursor:
        return fetch_subscription_state(cursor, user_id)


@bp.get("/trial")
@login_required
def trial():
    """Show the free-trial confirmation or the account's current trial status."""
    state = current_subscription_state(session["user_id"])
    return render_template(
        "subscription/trial.html",
        state=state,
        eligibility=trial_eligibility(state),
    )


@bp.post("/trial/confirm")
@login_required
def confirm_trial():
    """Start the trial through the database's atomic, idempotent operation."""
    connection = get_db()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT start_premium_trial(%s)", (session["user_id"],))
            trial_ends_at = cursor.fetchone()[0]
        connection.commit()
    except psycopg2.Error as error:
        connection.rollback()
        current_app.logger.exception(
            "Premium trial start failed for user_id=%s", session["user_id"]
        )
        error_text = str(error).lower()
        if "already used" in error_text:
            message = "This account has already used its one free trial."
        elif "premium account" in error_text:
            message = "Your account already has an active Premium subscription."
        else:
            message = (
                "The free trial could not be started. Your account was not changed."
            )
        flash(message, "danger")
        return redirect(url_for("subscription_trial.trial"))

    store_subscription_session("trial", trial_ends_at)
    flash("Your one-month Free Trial is now active.", "success")
    return redirect(url_for("subscription_trial.trial_success"))


@bp.get("/trial/success")
@login_required
def trial_success():
    """Show the saved trial dates after confirmation without repeating the POST."""
    state = current_subscription_state(session["user_id"])
    if state["effective_tier"] != "trial":
        flash("There is no active free trial on this account.", "warning")
        return redirect(url_for("subscription_trial.trial"))
    return render_template("subscription/trial_success.html", state=state)
