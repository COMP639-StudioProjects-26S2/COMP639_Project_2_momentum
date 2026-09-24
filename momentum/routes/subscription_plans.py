"""CMP2-3 subscription plan comparison page."""

from urllib.parse import urlencode

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from ..db import get_db


bp = Blueprint("subscription_plans", __name__, url_prefix="/subscription")

PAID_PLAN_CODES = ("monthly", "quarterly", "annual")


def plan_from_row(row):
    """Convert a subscription_plans row into template data."""
    return {
        "plan_code": row[0],
        "period_months": row[1],
        "discount_percent": row[2],
        "price_excluding_gst": row[3],
        "price_including_gst": row[4],
        "currency": row[5],
    }


def fetch_available_plans(cursor):
    """Load the available paid plans using database-owned prices."""
    cursor.execute(
        """
        SELECT plan_code, period_months, discount_percent,
               price_excluding_gst, price_including_gst, currency
        FROM subscription_plans
        WHERE is_available
          AND plan_code = ANY(%s)
        ORDER BY period_months
        """,
        (list(PAID_PLAN_CODES),),
    )
    return [plan_from_row(row) for row in cursor.fetchall()]


def paid_plan_is_available(cursor, plan_code):
    """Recheck plan availability when a signed-in user continues."""
    cursor.execute(
        """
        SELECT 1
        FROM subscription_plans
        WHERE plan_code = %s
          AND is_available
        """,
        (plan_code,),
    )
    return cursor.fetchone() is not None


@bp.get("/plans")
def plans():
    """Display Free Trial and all available paid plans."""
    connection = get_db()
    with connection.cursor() as cursor:
        available_plans = fetch_available_plans(cursor)

    return render_template(
        "subscription/plans.html",
        plans=available_plans,
        logged_in=session.get("user_id") is not None,
    )


@bp.post("/plans/select")
def select_plan():
    """Validate the selected plan and continue to the appropriate story."""
    if session.get("user_id") is None:
        flash("Log in or register before choosing a subscription plan.", "warning")
        return redirect(
            url_for(
                "auth.login",
                next=url_for("subscription_plans.plans"),
            )
        )

    plan_code = request.form.get("plan_code", "").strip().lower()

    if plan_code == "free_trial":
        return redirect("/subscription/trial")

    if plan_code not in PAID_PLAN_CODES:
        flash("Select an available subscription plan.", "danger")
        return redirect(url_for("subscription_plans.plans"))

    connection = get_db()
    with connection.cursor() as cursor:
        if not paid_plan_is_available(cursor, plan_code):
            flash("That subscription plan is no longer available.", "danger")
            return redirect(url_for("subscription_plans.plans"))

    query = urlencode({"plan_code": plan_code})
    return redirect(f"/subscription/purchase?{query}")
