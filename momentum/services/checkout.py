"""Simulated checkout validation and server-owned price calculations."""

import re
from datetime import date
from decimal import Decimal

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
