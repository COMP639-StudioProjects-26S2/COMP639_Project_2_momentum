import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock

from momentum.subscription_expiry import process_expired_subscriptions


class SubscriptionExpiryTests(unittest.TestCase):
    def test_runs_database_expiry_function_and_commits(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (2,)

        changed_count = process_expired_subscriptions(connection)

        self.assertEqual(changed_count, 2)
        cursor.execute.assert_called_once_with("SELECT expire_subscriptions()")
        connection.commit.assert_called_once()
        connection.rollback.assert_not_called()

    def test_can_use_an_explicit_timestamp_for_a_deterministic_run(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (1,)
        at = datetime(2026, 9, 23, tzinfo=timezone.utc)

        changed_count = process_expired_subscriptions(connection, at=at)

        self.assertEqual(changed_count, 1)
        cursor.execute.assert_called_once_with("SELECT expire_subscriptions(%s)", (at,))
        connection.commit.assert_called_once()

    def test_rolls_back_when_the_expiry_call_fails(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.execute.side_effect = RuntimeError("database unavailable")

        with self.assertRaisesRegex(RuntimeError, "database unavailable"):
            process_expired_subscriptions(connection)

        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
