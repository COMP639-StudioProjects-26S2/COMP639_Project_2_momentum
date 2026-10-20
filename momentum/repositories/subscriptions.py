"""Subscription plans, active periods, and user-scoped receipt reads.

Queries accept a caller-owned cursor and return dictionaries or None.
"""

from ..services.checkout import PLAN_CODES


def plan_from_row(row):
    """Map a six-column plan row to named fields, returning None if missing."""
    if row is None:
        return None
    return {
        "plan_code": row[0],
        "period_months": row[1],
        "discount_percent": row[2],
        "price_excluding_gst": row[3],
        "price_including_gst": row[4],
        "currency": row[5],
    }


def fetch_plans(cursor):
    """Return available paid plans ordered by period length as dictionaries."""
    cursor.execute(
        """
        SELECT plan_code, period_months, discount_percent,
               price_excluding_gst, price_including_gst, currency
        FROM subscription_plans
        WHERE is_available AND plan_code = ANY(%s)
        ORDER BY period_months
        """,
        (list(PLAN_CODES),),
    )
    return [plan_from_row(row) for row in cursor.fetchall()]


def fetch_plan(cursor, plan_code):
    """Return one available plan dictionary for its code, or None."""
    cursor.execute(
        """
        SELECT plan_code, period_months, discount_percent,
               price_excluding_gst, price_including_gst, currency
        FROM subscription_plans
        WHERE is_available AND plan_code = %s
        """,
        (plan_code,),
    )
    return plan_from_row(cursor.fetchone())


def fetch_active_premium(cursor, user_id):
    """Return the paid period that can be extended, using server state."""
    cursor.execute(
        """
        SELECT us.plan_code, us.period_ends_at, us.cancel_requested_at
        FROM user_subscriptions AS us
        WHERE us.user_id = %s
          AND subscription_tier_at(us.user_id) = 'premium'
        """,
        (user_id,),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return {
        "plan_code": row[0],
        "period_ends_at": row[1],
        "cancel_requested_at": row[2],
    }


def projected_renewal_end(cursor, user_id, plan_code):
    """Calculate the next end date with the same PostgreSQL calendar rule."""
    cursor.execute(
        """
        SELECT us.period_ends_at + make_interval(months => sp.period_months)
        FROM user_subscriptions AS us
        JOIN subscription_plans AS sp
          ON sp.plan_code = %s AND sp.is_available
        WHERE us.user_id = %s
          AND subscription_tier_at(us.user_id) = 'premium'
        """,
        (plan_code, user_id),
    )
    row = cursor.fetchone()
    return row[0] if row else None


def fetch_success_payment(cursor, payment_id, user_id):
    """Return receipt fields only for this payment's owner, or None."""
    cursor.execute(
        """
        SELECT transaction_reference, plan_code, period_months, total_paid,
               currency, period_started_at, period_ends_at
        FROM subscription_payments
        WHERE payment_id = %s AND user_id = %s
        """,
        (payment_id, user_id),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return {
        "payment_id": payment_id,
        "transaction_reference": row[0],
        "plan_code": row[1],
        "period_months": row[2],
        "total_paid": row[3],
        "currency": row[4],
        "period_started_at": row[5],
        "period_ends_at": row[6],
    }
