"""CMP2-8 payment history and immutable subscription receipts."""

from flask import Blueprint, render_template, session

from ..db import get_db
from .profile import login_required
from .subscription_purchase import COUNTRY_NAMES


bp = Blueprint("subscription_payments", __name__, url_prefix="/subscription")


def payment_from_row(row):
    """Map a subscription payment row to template-friendly named values."""
    return {
        "payment_id": row[0],
        "transaction_reference": row[1],
        "plan_code": row[2],
        "period_months": row[3],
        "discount_percent": row[4],
        "price_excluding_gst": row[5],
        "gst_rate": row[6],
        "gst_amount": row[7],
        "total_paid": row[8],
        "currency": row[9],
        "billing_country": row[10],
        "billing_country_name": COUNTRY_NAMES.get(row[10], row[10]),
        "period_started_at": row[11],
        "period_ends_at": row[12],
        "completed_at": row[13],
    }


PAYMENT_COLUMNS = """
    payment_id, transaction_reference, plan_code, period_months,
    discount_percent, price_excluding_gst, gst_rate, gst_amount,
    total_paid, currency, billing_country, period_started_at,
    period_ends_at, completed_at
"""


@bp.get("/payments")
@login_required
def payment_history():
    """Show only the signed-in user's completed payments, newest first."""
    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            SELECT {PAYMENT_COLUMNS}
            FROM subscription_payments
            WHERE user_id = %s
            ORDER BY completed_at DESC, payment_id DESC
            """,
            (session["user_id"],),
        )
        payments = [payment_from_row(row) for row in cursor.fetchall()]
        cursor.execute(
            "SELECT subscription_tier_at(%s) = 'premium'",
            (session["user_id"],),
        )
        tier_row = cursor.fetchone()
        has_active_premium = bool(tier_row and tier_row[0])
    return render_template(
        "subscription/payment_history.html",
        payments=payments,
        has_active_premium=has_active_premium,
    )


@bp.get("/payments/<int:payment_id>/receipt")
@login_required
def payment_receipt(payment_id):
    """Show an immutable receipt owned by the signed-in user."""
    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            SELECT {PAYMENT_COLUMNS}
            FROM subscription_payments
            WHERE payment_id = %s AND user_id = %s
            """,
            (payment_id, session["user_id"]),
        )
        row = cursor.fetchone()
    if row is None:
        return render_template("errors/http_error.html", code=404), 404
    return render_template(
        "subscription/payment_receipt.html",
        payment=payment_from_row(row),
    )
