"""Shared interpretation of the current user's display timezone."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import has_request_context, session

DEFAULT_TIMEZONE = ZoneInfo("Pacific/Auckland")


def user_time_zone():
    """Return a ZoneInfo for the session, or Auckland for absent/invalid values.

    This helper also works outside a request so calculations can run in tests
    and background jobs without requiring a Flask session.
    """
    name = (
        session.get("timezone", "Pacific/Auckland")
        if has_request_context()
        else "Pacific/Auckland"
    )
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, TypeError, ValueError):
        return DEFAULT_TIMEZONE
