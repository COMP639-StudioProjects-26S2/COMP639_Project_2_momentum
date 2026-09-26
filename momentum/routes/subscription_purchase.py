"""CMP2-5 simulated Premium subscription checkout."""

import re
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

import psycopg2
from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from ..db import get_db
from ..subscription_state import store_subscription_session
from .profile import login_required


bp = Blueprint("subscription_purchase", __name__, url_prefix="/subscription")

PLAN_CODES = ("monthly", "quarterly", "annual")
COUNTRY_CHOICES = (
    ("NZ", "New Zealand"),
    ("AU", "Australia"),
    ("CA", "Canada"),
    ("CN", "China"),
    ("FJ", "Fiji"),
    ("GB", "United Kingdom"),
    ("IN", "India"),
    ("JP", "Japan"),
    ("MY", "Malaysia"),
    ("OT", "Other country"),
    ("PH", "Philippines"),
    ("SG", "Singapore"),
    ("US", "United States"),
    ("ZA", "South Africa"),
)
COUNTRY_NAMES = dict(COUNTRY_CHOICES)
EXPIRY_PATTERN = re.compile(r"^(0[1-9]|1[0-2])/(\d{4})$")
CONFIRMATION_MAX_AGE_SECONDS = 15 * 60


def confirmation_serializer():
    """Sign non-sensitive checkout state so browser edits cannot alter it."""
    return URLSafeTimedSerializer(
        current_app.config["SECRET_KEY"],
        salt="premium-purchase-confirmation-v1",
    )


def safe_form_values(form):
    """Return only non-card fields that are safe to redisplay."""
    return {
        "plan_code": form.get("plan_code", "").strip().lower(),
        "billing_address": form.get("billing_address", "").strip(),
        "billing_country": form.get("billing_country", "NZ").strip().upper(),
    }


def validate_checkout(form, today=None):
    """Validate fictional payment fields without returning or retaining them."""
    today = today or date.today()
    values = safe_form_values(form)
    errors = []

    if values["plan_code"] not in PLAN_CODES:
        errors.append("Select a Monthly, Quarterly, or Annual plan.")

    card_number = re.sub(r"[ -]", "", form.get("card_number", ""))
    if not re.fullmatch(r"\d{12,19}", card_number):
        errors.append("Enter a fictional card number containing 12 to 19 digits.")

    expiry = form.get("expiry_date", "").strip()
    expiry_match = EXPIRY_PATTERN.fullmatch(expiry)
    if expiry_match is None:
        errors.append("Enter the expiry date as MM/YYYY.")
    else:
        expiry_month = int(expiry_match.group(1))
        expiry_year = int(expiry_match.group(2))
        if (expiry_year, expiry_month) < (today.year, today.month):
            errors.append("Enter an expiry date that has not passed.")

    if not re.fullmatch(r"\d{3,4}", form.get("cvv", "").strip()):
        errors.append("Enter a fictional 3- or 4-digit CVV.")

    if not values["billing_address"]:
        errors.append("Enter a billing address.")
    elif len(values["billing_address"]) > 500:
        errors.append("Billing address must be 500 characters or fewer.")

    if values["billing_country"] not in COUNTRY_NAMES:
        errors.append("Select a billing country from the list.")

    return values, errors


def plan_from_row(row):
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


def price_summary(plan, billing_country):
    """Calculate display totals from the server-owned plan record."""
    excluding_gst = Decimal(plan["price_excluding_gst"])
    if billing_country == "NZ":
        total = Decimal(plan["price_including_gst"])
        gst_amount = total - excluding_gst
    else:
        total = excluding_gst
        gst_amount = Decimal("0.00")
    return {
        "price_excluding_gst": excluding_gst,
        "gst_amount": gst_amount,
        "total": total,
    }


def load_checkout_page(values=None, errors=(), status_code=200):
    connection = get_db()
    with connection.cursor() as cursor:
        plans = fetch_plans(cursor)
    return (
        render_template(
            "subscription/purchase.html",
            plans=plans,
            countries=COUNTRY_CHOICES,
            form=values or {"plan_code": "monthly", "billing_country": "NZ"},
            errors=errors,
        ),
        status_code,
    )


@bp.route("/purchase", methods=("GET", "POST"))
@login_required
def purchase():
    """Collect and validate fictional payment details, then show a review."""
    if request.method == "GET":
        selected_plan = request.args.get("plan_code", "monthly").strip().lower()
        if selected_plan not in PLAN_CODES:
            selected_plan = "monthly"
        return load_checkout_page(
            {"plan_code": selected_plan, "billing_country": "NZ"}
        )

    values, errors = validate_checkout(request.form)
    if errors:
        return load_checkout_page(values, errors, 400)

    connection = get_db()
    with connection.cursor() as cursor:
        plan = fetch_plan(cursor, values["plan_code"])
    if plan is None:
        return load_checkout_page(
            values,
            ["That subscription plan is no longer available. Select another plan."],
            400,
        )

    confirmation_token = confirmation_serializer().dumps(
        {
            "user_id": session["user_id"],
            "plan_code": plan["plan_code"],
            "billing_country": values["billing_country"],
            "idempotency_key": uuid4().hex,
        }
    )
    return render_template(
        "subscription/purchase_review.html",
        plan=plan,
        country_name=COUNTRY_NAMES[values["billing_country"]],
        pricing=price_summary(plan, values["billing_country"]),
        confirmation_token=confirmation_token,
    )


def process_purchase(connection, user_id, plan_code, billing_country, idempotency_key):
    """Complete payment and return its immutable receipt summary atomically."""
    transaction_reference = (
        f"MOM-{datetime.now(timezone.utc):%Y%m%d%H%M%S}-{uuid4().hex[:12].upper()}"
    )
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT complete_simulated_subscription_purchase(%s, %s, %s, %s, %s)
            """,
            (
                user_id,
                plan_code,
                billing_country,
                transaction_reference,
                idempotency_key,
            ),
        )
        payment_id = cursor.fetchone()[0]
        cursor.execute(
            """
            SELECT payment_id, transaction_reference, plan_code, period_months,
                   price_excluding_gst, gst_amount, total_paid, currency,
                   billing_country, period_started_at, period_ends_at
            FROM subscription_payments
            WHERE payment_id = %s AND user_id = %s
            """,
            (payment_id, user_id),
        )
        payment = cursor.fetchone()
    if payment is None:
        raise psycopg2.DatabaseError("Completed payment could not be read back")
    connection.commit()
    return payment_id, payment[10]


@bp.post("/purchase/confirm")
@login_required
def confirm_purchase():
    """Confirm a reviewed checkout using only signed, non-sensitive state."""
    token = request.form.get("confirmation_token", "")
    try:
        checkout = confirmation_serializer().loads(
            token,
            max_age=CONFIRMATION_MAX_AGE_SECONDS,
        )
    except SignatureExpired:
        flash("Checkout confirmation expired. Enter the fictional payment details again.", "warning")
        return redirect(url_for("subscription_purchase.purchase"))
    except BadSignature:
        flash("Checkout confirmation was invalid. Review the payment details again.", "danger")
        return redirect(url_for("subscription_purchase.purchase"))

    if (
        checkout.get("user_id") != session["user_id"]
        or checkout.get("plan_code") not in PLAN_CODES
        or checkout.get("billing_country") not in COUNTRY_NAMES
        or not re.fullmatch(r"[0-9a-f]{32}", checkout.get("idempotency_key", ""))
    ):
        flash("Checkout confirmation was invalid. Review the payment details again.", "danger")
        return redirect(url_for("subscription_purchase.purchase"))

    connection = get_db()
    try:
        payment_id, period_ends_at = process_purchase(
            connection,
            session["user_id"],
            checkout["plan_code"],
            checkout["billing_country"],
            checkout["idempotency_key"],
        )
    except psycopg2.Error as error:
        connection.rollback()
        current_app.logger.exception(
            "Simulated subscription purchase failed for user_id=%s",
            session["user_id"],
        )
        if "active Premium period already exists" in str(error):
            message = (
                "Your account already has an active Premium subscription. "
                "A second subscription was not created."
            )
        else:
            message = (
                "The simulated payment could not be completed. Nothing was charged "
                "and your subscription was not changed."
            )
        flash(
            message,
            "danger",
        )
        return redirect(url_for("subscription_purchase.purchase"))

    store_subscription_session("premium", period_ends_at)
    return redirect(
        url_for("subscription_purchase.purchase_success", payment_id=payment_id)
    )


@bp.get("/purchase/success/<int:payment_id>")
@login_required
def purchase_success(payment_id):
    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT transaction_reference, plan_code, period_months, total_paid,
                   currency, period_started_at, period_ends_at
            FROM subscription_payments
            WHERE payment_id = %s AND user_id = %s
            """,
            (payment_id, session["user_id"]),
        )
        row = cursor.fetchone()
    if row is None:
        return render_template("errors/http_error.html", code=404), 404
    payment = {
        "payment_id": payment_id,
        "transaction_reference": row[0],
        "plan_code": row[1],
        "period_months": row[2],
        "total_paid": row[3],
        "currency": row[4],
        "period_started_at": row[5],
        "period_ends_at": row[6],
    }
    return render_template("subscription/purchase_success.html", payment=payment)
