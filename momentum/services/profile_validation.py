"""Normalise profile form mappings and return user-facing field errors."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .account_validation import EMAIL_PATTERN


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
    """Return error strings for normalised email, names, and timezone values.

    `values` must contain the keys returned by form_values(). Uniqueness and
    image validation are performed separately at their persistence boundaries.
    """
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
