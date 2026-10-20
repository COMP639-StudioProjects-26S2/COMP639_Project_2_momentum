"""CMP2-4 subscription status and end-of-period cancellation."""

from hmac import compare_digest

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

from ..auth import login_required
from ..db import get_db
from ..subscription_state import store_subscription_session

bp = Blueprint("subscription_management", __name__, url_prefix="/subscription")


@bp.post("/reminder/dismiss")
@login_required
def dismiss_expiry_reminder():
    token = session.get("subscription_reminder_token", "")
    if not token or not compare_digest(
        token.encode(), request.form.get("token", "").encode()
    ):
        abort(403)
    expires_at = session.get("subscription_expires_at", "")
    if not expires_at:
        abort(409)
    connection = get_db()
    with connection.cursor() as cursor:
        # Match the expiry stored in the form session so an old browser page
        # cannot dismiss the reminder for a newly renewed subscription.
        cursor.execute(
            """
            UPDATE user_subscriptions
            SET expiry_reminder_dismissed_for = CASE
                    WHEN status = 'trial' THEN trial_ends_at
                    WHEN status = 'premium' THEN period_ends_at
                END
            WHERE user_id = %s
              AND status IN ('trial', 'premium')
              AND CASE
                    WHEN status = 'trial' THEN trial_ends_at
                    WHEN status = 'premium' THEN period_ends_at
                  END = %s::timestamptz
            RETURNING expiry_reminder_dismissed_for
            """,
            (session["user_id"], expires_at),
        )
        row = cursor.fetchone()
    if row is None:
        connection.rollback()
        abort(409)
    connection.commit()
    session["subscription_reminder_dismissed_for"] = row[0].isoformat()
    target = request.form.get("next", "")
    if (
        not target.startswith("/")
        or target.startswith("//")
        or any(char in target for char in ("\\", "\r", "\n", "\t"))
    ):
        target = url_for("projects.project_list")
    return redirect(target)


def subscription_from_row(row):
    """Convert the current account row into safe display data."""
    if row is None:
        return {
            "status": "free",
            "status_label": "Free",
            "trial_started_at": None,
            "trial_ends_at": None,
            "plan_code": None,
            "plan_name": None,
            "period_months": None,
            "period_started_at": None,
            "period_ends_at": None,
            "cancel_requested_at": None,
        }

    status = row[0] if row[0] in {"free", "trial", "premium"} else "free"
    plan_code = row[3] if status == "premium" else None
    return {
        "status": status,
        "status_label": status.title(),
        "trial_started_at": row[1] if status == "trial" else None,
        "trial_ends_at": row[2] if status == "trial" else None,
        "plan_code": plan_code,
        "plan_name": plan_code.replace("_", " ").title() if plan_code else None,
        "period_months": row[4] if status == "premium" else None,
        "period_started_at": row[5] if status == "premium" else None,
        "period_ends_at": row[6] if status == "premium" else None,
        "cancel_requested_at": row[7] if status == "premium" else None,
    }


def fetch_subscription(cursor, user_id):
    """Load the user's effective tier and relevant dates from server data."""
    cursor.execute(
        """
        SELECT subscription_tier_at(u.user_id),
               us.trial_started_at, us.trial_ends_at,
               us.plan_code, sp.period_months,
               us.period_started_at, us.period_ends_at,
               us.cancel_requested_at
        FROM users u
        LEFT JOIN user_subscriptions us ON us.user_id = u.user_id
        LEFT JOIN subscription_plans sp ON sp.plan_code = us.plan_code
        WHERE u.user_id = %s
        """,
        (user_id,),
    )
    return subscription_from_row(cursor.fetchone())


def sync_nav_status(subscription):
    # The effective database tier is authoritative; the session only caches it
    # so the plan badge can render without another query on every page.
    if subscription["status"] == "trial":
        expires_at = subscription["trial_ends_at"]
    elif subscription["status"] == "premium":
        expires_at = subscription["period_ends_at"]
    else:
        expires_at = None
    store_subscription_session(subscription["status"], expires_at)


@bp.get("/manage")
@login_required
def manage_subscription():
    """Show the signed-in user's current access and subscription dates."""
    connection = get_db()
    with connection.cursor() as cursor:
        subscription = fetch_subscription(cursor, session["user_id"])
    sync_nav_status(subscription)
    return render_template(
        "subscription/manage.html",
        subscription=subscription,
    )


@bp.route("/manage/cancel", methods=("GET", "POST"))
@login_required
def cancel_subscription():
    """Request and confirm cancellation at the current paid period end."""
    connection = get_db()

    if request.method == "GET":
        with connection.cursor() as cursor:
            subscription = fetch_subscription(cursor, session["user_id"])
        sync_nav_status(subscription)
        if subscription["status"] != "premium":
            flash("There is no active paid subscription to cancel.", "warning")
            return redirect(url_for("subscription_management.manage_subscription"))
        if subscription["cancel_requested_at"] is not None:
            flash(
                "Cancellation is already scheduled for the current period end.", "info"
            )
            return redirect(url_for("subscription_management.manage_subscription"))
        return render_template(
            "subscription/cancel_confirmation.html",
            subscription=subscription,
        )

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT cancel_premium_at_period_end(%s)",
                (session["user_id"],),
            )
            period_ends_at = cursor.fetchone()[0]
        connection.commit()
    except (psycopg2.Error, TypeError, IndexError):
        connection.rollback()
        flash("There is no active paid subscription to cancel.", "warning")
        return redirect(url_for("subscription_management.manage_subscription"))

    store_subscription_session("premium", period_ends_at)
    flash(
        "Cancellation confirmed. Premium access continues until "
        f"{period_ends_at:%d %b %Y}.",
        "success",
    )
    return redirect(url_for("subscription_management.manage_subscription"))
