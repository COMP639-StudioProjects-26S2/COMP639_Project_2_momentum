import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import psycopg2

from momentum import create_app


TRIAL_START = datetime(2026, 9, 1, tzinfo=timezone.utc)
TRIAL_END = datetime(2026, 10, 1, tzinfo=timezone.utc)
PREMIUM_START = datetime(2026, 9, 23, tzinfo=timezone.utc)
PREMIUM_END = datetime(2026, 10, 23, tzinfo=timezone.utc)
CANCEL_REQUESTED = datetime(2026, 9, 24, tzinfo=timezone.utc)


class SubscriptionManagementTests(unittest.TestCase):
    def setUp(self):
        # Keep fixed subscription fixtures independent of the machine's date.
        clock_patch = patch("momentum.subscription_state.datetime", wraps=datetime)
        clock = clock_patch.start()
        self.addCleanup(clock_patch.stop)
        clock.now.return_value = datetime(2026, 9, 24, tzinfo=timezone.utc)
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "andy"
            session["subscription_status"] = "free"

    @staticmethod
    def connection(row):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = row
        return connection, cursor

    def test_login_is_required(self):
        client = self.app.test_client()
        response = client.get("/subscription/manage")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

    def test_free_user_sees_free_status_without_cancellation_action(self):
        connection, _ = self.connection(("free", None, None, None, None, None, None, None))
        with patch("momentum.routes.subscription_management.get_db", return_value=connection):
            response = self.client.get("/subscription/manage")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Free access", response.data)
        self.assertIn(b'href="/subscription/payments"', response.data)
        self.assertIn(b"Premium access is not active", response.data)
        self.assertNotIn(b"Request cancellation", response.data)
        self.assertNotIn(b"Renew subscription", response.data)

    def test_trial_user_sees_expiry_without_cancellation_action(self):
        row = ("trial", TRIAL_START, TRIAL_END, None, None, None, None, None)
        connection, _ = self.connection(row)
        with patch(
            "momentum.routes.subscription_management.get_db", return_value=connection
        ), patch("momentum.subscription_state.datetime") as mocked_datetime:
            mocked_datetime.fromisoformat.side_effect = datetime.fromisoformat
            mocked_datetime.now.return_value = datetime(
                2026, 9, 15, tzinfo=timezone.utc
            )
            response = self.client.get("/subscription/manage")
        self.assertIn(b"Free Trial active", response.data)
        self.assertIn(b"01 Oct 2026", response.data)
        self.assertNotIn(b"Request cancellation", response.data)
        self.assertNotIn(b"Renew subscription", response.data)
        with self.client.session_transaction() as session:
            self.assertEqual(session["subscription_status"], "trial")

    def test_premium_user_sees_plan_dates_status_and_cancellation_action(self):
        row = (
            "premium", None, None, "monthly", 1,
            PREMIUM_START, PREMIUM_END, None,
        )
        connection, _ = self.connection(row)
        with patch("momentum.routes.subscription_management.get_db", return_value=connection):
            response = self.client.get("/subscription/manage")
        for text in (b"Premium access active", b"Monthly", b"23 Sep 2026", b"23 Oct 2026", b"Active", b"Renew subscription", b"Request cancellation"):
            self.assertIn(text, response.data)

    def test_scheduled_cancellation_shows_effective_date_without_action(self):
        row = (
            "premium", None, None, "monthly", 1,
            PREMIUM_START, PREMIUM_END, CANCEL_REQUESTED,
        )
        connection, _ = self.connection(row)
        with patch("momentum.routes.subscription_management.get_db", return_value=connection):
            response = self.client.get("/subscription/manage")
        self.assertIn(b"Cancellation scheduled", response.data)
        self.assertIn(b"Premium access continues until 23 Oct 2026", response.data)
        self.assertIn(b"Renew subscription", response.data)
        self.assertNotIn(b"Request cancellation", response.data)

    def test_premium_user_can_open_confirmation_page(self):
        with self.client.session_transaction() as session:
            session["subscription_status"] = "premium"
        row = (
            "premium", None, None, "annual", 12,
            PREMIUM_START, PREMIUM_END, None,
        )
        connection, _ = self.connection(row)
        with patch("momentum.routes.subscription_management.get_db", return_value=connection):
            response = self.client.get("/subscription/manage/cancel")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Confirm cancellation", response.data)
        self.assertIn(b"Access continues until 23 Oct 2026", response.data)

    def test_free_and_trial_users_cannot_open_cancellation_confirmation(self):
        for status, row in (
            ("free", ("free", None, None, None, None, None, None, None)),
            ("trial", ("trial", TRIAL_START, TRIAL_END, None, None, None, None, None)),
        ):
            with self.subTest(status=status):
                with self.client.session_transaction() as session:
                    session["subscription_status"] = status
                connection, _ = self.connection(row)
                with patch("momentum.routes.subscription_management.get_db", return_value=connection):
                    response = self.client.get("/subscription/manage/cancel")
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.headers["Location"], "/subscription/manage")

    def test_confirming_cancellation_keeps_premium_until_period_end(self):
        with self.client.session_transaction() as session:
            session["subscription_status"] = "premium"
        connection, cursor = self.connection((PREMIUM_END,))
        with patch("momentum.routes.subscription_management.get_db", return_value=connection):
            response = self.client.post("/subscription/manage/cancel")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/subscription/manage")
        query, values = cursor.execute.call_args.args
        self.assertIn("cancel_premium_at_period_end", query)
        self.assertEqual(values, (7,))
        connection.commit.assert_called_once()
        with self.client.session_transaction() as session:
            self.assertEqual(session["subscription_status"], "premium")
            self.assertEqual(session["subscription_expires_at"], PREMIUM_END.isoformat())

    def test_repeated_cancellation_returns_same_end_date_without_error(self):
        with self.client.session_transaction() as session:
            session["subscription_status"] = "premium"
        connection, cursor = self.connection((PREMIUM_END,))
        with patch("momentum.routes.subscription_management.get_db", return_value=connection):
            first = self.client.post("/subscription/manage/cancel")
            second = self.client.post("/subscription/manage/cancel")
        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 302)
        self.assertEqual(cursor.execute.call_count, 2)
        self.assertEqual(connection.commit.call_count, 2)

    def test_database_failure_rolls_back_and_shows_no_active_subscription(self):
        with self.client.session_transaction() as session:
            session["subscription_status"] = "premium"
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.execute.side_effect = psycopg2.DatabaseError("no active subscription")
        with patch("momentum.routes.subscription_management.get_db", return_value=connection):
            response = self.client.post("/subscription/manage/cancel")
        self.assertEqual(response.status_code, 302)
        connection.rollback.assert_called_once()

    def test_navbar_status_indicator_distinguishes_all_account_tiers(self):
        for status, label in (("free", b"Free"), ("trial", b"Trial"), ("premium", b"Premium")):
            with self.subTest(status=status):
                with self.client.session_transaction() as session:
                    session["subscription_status"] = status
                connection, _ = self.connection(("free", None, None, None, None, None, None, None))
                with patch("momentum.routes.subscription_plans.get_db", return_value=connection):
                    response = self.client.get("/subscription/plans")
                self.assertIn(f"subscription-tier-{status}".encode(), response.data)
                self.assertIn(label, response.data)


if __name__ == "__main__":
    unittest.main()
