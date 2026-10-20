"""CMP2-5 simulated Premium subscription checkout."""

import re
from datetime import datetime, timezone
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

from ..auth import login_required
from ..db import get_db
from ..repositories.subscriptions import (
    fetch_active_premium,
    fetch_plan,
    fetch_plans,
    fetch_success_payment,
    projected_renewal_end,
)
from ..services.checkout import (
    CONFIRMATION_MAX_AGE_SECONDS,
    COUNTRY_CHOICES,
    COUNTRY_NAMES,
    PLAN_CODES,
    price_summary,
    validate_checkout,
)
from ..subscription_state import store_subscription_session

bp = Blueprint("subscription_purchase", __name__, url_prefix="/subscription")


def confirmation_serializer():
    """Sign non-sensitive checkout state so browser edits cannot alter it."""
    return URLSafeTimedSerializer(
        current_app.config["SECRET_KEY"],
        salt="premium-purchase-confirmation-v1",
    )


def renewal_serializer():
    """Keep renewal confirmation tokens separate from new purchases."""
    return URLSafeTimedSerializer(
        current_app.config["SECRET_KEY"],
        salt="premium-renewal-confirmation-v1",
    )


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
            renewal=False,
            current_subscription=None,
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
        return load_checkout_page({"plan_code": selected_plan, "billing_country": "NZ"})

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


def load_renewal_page(current_subscription, values=None, errors=(), status_code=200):
    connection = get_db()
    with connection.cursor() as cursor:
        plans = fetch_plans(cursor)
    return (
        render_template(
            "subscription/purchase.html",
            plans=plans,
            countries=COUNTRY_CHOICES,
            form=values
            or {
                "plan_code": current_subscription["plan_code"],
                "billing_country": "NZ",
            },
            errors=errors,
            renewal=True,
            current_subscription=current_subscription,
        ),
        status_code,
    )


@bp.route("/renew", methods=("GET", "POST"))
@login_required
def renew():
    """Review a prepaid extension of an active Premium subscription."""
    connection = get_db()
    with connection.cursor() as cursor:
        current_subscription = fetch_active_premium(cursor, session["user_id"])
    if current_subscription is None:
        flash("Only an active Premium subscription can be renewed.", "warning")
        return redirect(url_for("subscription_management.manage_subscription"))

    if request.method == "GET":
        selected_plan = (
            request.args.get("plan_code", current_subscription["plan_code"])
            .strip()
            .lower()
        )
        if selected_plan not in PLAN_CODES:
            selected_plan = current_subscription["plan_code"]
        return load_renewal_page(
            current_subscription,
            {"plan_code": selected_plan, "billing_country": "NZ"},
        )

    values, errors = validate_checkout(request.form)
    if errors:
        return load_renewal_page(current_subscription, values, errors, 400)

    with connection.cursor() as cursor:
        plan = fetch_plan(cursor, values["plan_code"])
        projected_end = projected_renewal_end(
            cursor, session["user_id"], values["plan_code"]
        )
    if plan is None or projected_end is None:
        return load_renewal_page(
            current_subscription,
            values,
            ["That subscription plan is no longer available. Select another plan."],
            400,
        )

    # Carry only server-approved checkout choices to confirmation. Card details
    # have already been validated and are deliberately excluded from the token.
    confirmation_token = renewal_serializer().dumps(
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
        renewal=True,
        current_period_ends_at=current_subscription["period_ends_at"],
        projected_period_ends_at=projected_end,
        cancellation_will_clear=(
            current_subscription["cancel_requested_at"] is not None
        ),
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


def process_renewal(connection, user_id, plan_code, billing_country, idempotency_key):
    """Extend Premium and return the immutable renewal receipt atomically."""
    transaction_reference = (
        f"MOM-{datetime.now(timezone.utc):%Y%m%d%H%M%S}-{uuid4().hex[:12].upper()}"
    )
    with connection.cursor() as cursor:
        # The database function owns locking, idempotency, payment creation, and
        # the subscription end-date update so they succeed or fail together.
        cursor.execute(
            """
            SELECT complete_simulated_subscription_renewal(%s, %s, %s, %s, %s)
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
        raise psycopg2.DatabaseError("Completed renewal could not be read back")
    connection.commit()
    return payment_id, payment[10]


@bp.post("/renew/confirm")
@login_required
def confirm_renewal():
    """Confirm a reviewed renewal using signed, non-sensitive state."""
    token = request.form.get("confirmation_token", "")
    try:
        checkout = renewal_serializer().loads(
            token,
            max_age=CONFIRMATION_MAX_AGE_SECONDS,
        )
    except SignatureExpired:
        flash(
            "Renewal confirmation expired. Enter the fictional payment details again.",
            "warning",
        )
        return redirect(url_for("subscription_purchase.renew"))
    except BadSignature:
        flash(
            "Renewal confirmation was invalid. Review the payment details again.",
            "danger",
        )
        return redirect(url_for("subscription_purchase.renew"))

    if (
        checkout.get("user_id") != session["user_id"]
        or checkout.get("plan_code") not in PLAN_CODES
        or checkout.get("billing_country") not in COUNTRY_NAMES
        or not re.fullmatch(r"[0-9a-f]{32}", checkout.get("idempotency_key", ""))
    ):
        flash(
            "Renewal confirmation was invalid. Review the payment details again.",
            "danger",
        )
        return redirect(url_for("subscription_purchase.renew"))

    connection = get_db()
    try:
        payment_id, period_ends_at = process_renewal(
            connection,
            session["user_id"],
            checkout["plan_code"],
            checkout["billing_country"],
            checkout["idempotency_key"],
        )
    except psycopg2.Error as error:
        connection.rollback()
        current_app.logger.exception(
            "Simulated subscription renewal failed for user_id=%s",
            session["user_id"],
        )
        if "active Premium subscription is required" in str(error):
            message = "Only an active Premium subscription can be renewed."
        else:
            message = (
                "The simulated renewal payment could not be completed. Nothing "
                "was charged and your subscription was not changed."
            )
        flash(message, "danger")
        return redirect(url_for("subscription_purchase.renew"))

    # Refresh the cached navigation tier immediately after the database commit.
    store_subscription_session("premium", period_ends_at)
    return redirect(
        url_for("subscription_purchase.renewal_success", payment_id=payment_id)
    )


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
        flash(
            "Checkout confirmation expired. Enter the fictional payment details again.",
            "warning",
        )
        return redirect(url_for("subscription_purchase.purchase"))
    except BadSignature:
        flash(
            "Checkout confirmation was invalid. Review the payment details again.",
            "danger",
        )
        return redirect(url_for("subscription_purchase.purchase"))

    if (
        checkout.get("user_id") != session["user_id"]
        or checkout.get("plan_code") not in PLAN_CODES
        or checkout.get("billing_country") not in COUNTRY_NAMES
        or not re.fullmatch(r"[0-9a-f]{32}", checkout.get("idempotency_key", ""))
    ):
        flash(
            "Checkout confirmation was invalid. Review the payment details again.",
            "danger",
        )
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
        payment = fetch_success_payment(cursor, payment_id, session["user_id"])
    if payment is None:
        return render_template("errors/http_error.html", code=404), 404
    return render_template(
        "subscription/purchase_success.html", payment=payment, renewal=False
    )


@bp.get("/renew/success/<int:payment_id>")
@login_required
def renewal_success(payment_id):
    connection = get_db()
    with connection.cursor() as cursor:
        payment = fetch_success_payment(cursor, payment_id, session["user_id"])
    if payment is None:
        return render_template("errors/http_error.html", code=404), 404
    return render_template(
        "subscription/purchase_success.html", payment=payment, renewal=True
    )
