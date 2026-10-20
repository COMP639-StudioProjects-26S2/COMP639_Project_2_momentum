"""Keep the navigation subscription indicator aligned with server state."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import abort, session

SUBSCRIPTION_STATUSES = {"free", "trial", "premium"}
_UNSET = object()


def has_premium_access(cursor, user_id):
    """Return live Trial/Premium access using the caller's transaction, not a badge."""
    cursor.execute("SELECT subscription_tier_at(%s)", (user_id,))
    row = cursor.fetchone()
    return bool(row) and str(row[0]).lower() in {"trial", "premium"}


def require_premium_access(cursor, user_id):
    """Reject a paid-feature action when its live entitlement has expired."""
    if not has_premium_access(cursor, user_id):
        abort(403)


def subscription_expiry_reminder(now=None):
    """Describe an upcoming expiry using the state refreshed for this request."""
    if not session.get("user_id"):
        return None
    status = session.get("subscription_status")
    if status not in {"trial", "premium"}:
        return None
    try:
        expires_at = _normalise_datetime(
            datetime.fromisoformat(session.get("subscription_expires_at", ""))
        )
    except (TypeError, ValueError):
        return None
    try:
        dismissed_for = _normalise_datetime(
            datetime.fromisoformat(
                session.get("subscription_reminder_dismissed_for", "")
            )
        )
    except (TypeError, ValueError):
        dismissed_for = None
    # Dismissal belongs to one exact expiry date. A later renewal changes the
    # date, so the user can receive one reminder for the new period.
    if dismissed_for == expires_at:
        return None
    now = now or datetime.now(timezone.utc)
    if not now < expires_at <= now + timedelta(days=7):
        return None
    return {
        "plan": status.title(),
        "date": expires_at.astimezone(ZoneInfo("Pacific/Auckland")).strftime(
            "%d %b %Y"
        ),
    }


def _normalise_datetime(value):
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def store_subscription_session(status, expires_at=None, reminder_dismissed_for=_UNSET):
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
    if reminder_dismissed_for is not _UNSET:
        reminder_dismissed_for = _normalise_datetime(reminder_dismissed_for)
        if reminder_dismissed_for is None:
            session.pop("subscription_reminder_dismissed_for", None)
        else:
            session["subscription_reminder_dismissed_for"] = (
                reminder_dismissed_for.isoformat()
            )
    return status


def refresh_subscription_session():
    """Downgrade an expired session indicator without querying on every page."""
    status = session.get("subscription_status", "free")
    expires_at_text = session.get("subscription_expires_at")
    if status not in {"trial", "premium"} or not expires_at_text:
        session["subscription_status"] = (
            status if status in SUBSCRIPTION_STATUSES else "free"
        )
        return
    try:
        expires_at = datetime.fromisoformat(expires_at_text)
    except (TypeError, ValueError):
        store_subscription_session("free")
        return
    store_subscription_session(status, expires_at)
