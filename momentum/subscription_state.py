"""Keep the navigation subscription indicator aligned with server state."""

from datetime import datetime, timezone

from flask import session


SUBSCRIPTION_STATUSES = {"free", "trial", "premium"}


def _normalise_datetime(value):
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def store_subscription_session(status, expires_at=None):
    """Store safe, minimal subscription state for the static navbar indicator."""
    status = status if status in SUBSCRIPTION_STATUSES else "free"
    expires_at = _normalise_datetime(expires_at)
    if status in {"trial", "premium"} and expires_at is not None:
        if expires_at <= datetime.now(timezone.utc):
            status = "free"
            expires_at = None

    session["subscription_status"] = status
    if expires_at is None:
        session.pop("subscription_expires_at", None)
    else:
        session["subscription_expires_at"] = expires_at.isoformat()
    return status


def refresh_subscription_session():
    """Downgrade an expired session indicator without querying on every page."""
    status = session.get("subscription_status", "free")
    expires_at_text = session.get("subscription_expires_at")
    if status not in {"trial", "premium"} or not expires_at_text:
        session["subscription_status"] = status if status in SUBSCRIPTION_STATUSES else "free"
        return
    try:
        expires_at = datetime.fromisoformat(expires_at_text)
    except (TypeError, ValueError):
        store_subscription_session("free")
        return
    store_subscription_session(status, expires_at)
