"""Execute the idempotent subscription-expiry maintenance task.

The database owns the rules that decide whether a trial or paid subscription
has expired.  Keeping this module deliberately small makes it safe to run
from a scheduled PythonAnywhere task as well as during an application deploy.
"""

from . import create_app
from .db import get_db


def process_expired_subscriptions(connection, at=None):
    """Expire due subscriptions and return the number of changed accounts.

    ``expire_subscriptions`` only changes active trial/premium rows whose end
    timestamp has passed, so calling this repeatedly is safe.  ``at`` exists
    for deterministic tests and one-off maintenance; normal scheduled runs
    use PostgreSQL's current timestamp.
    """
    try:
        with connection.cursor() as cursor:
            if at is None:
                cursor.execute("SELECT expire_subscriptions()")
            else:
                cursor.execute("SELECT expire_subscriptions(%s)", (at,))
            changed_count = cursor.fetchone()[0]
        connection.commit()
        return changed_count
    except Exception:
        connection.rollback()
        raise


def main():
    """Run one expiry pass for a scheduler invocation."""
    app = create_app()
    with app.app_context():
        changed_count = process_expired_subscriptions(get_db())
    print(f"Expired {changed_count} subscription(s).")


if __name__ == "__main__":
    main()
