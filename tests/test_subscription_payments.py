import unittest
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import MagicMock, patch

from momentum import create_app


def payment_row(payment_id=42, reference="MOM-20260924120000-ABC123"):
    return (
        payment_id,
        reference,
        "quarterly",
        3,
        Decimal("5.00"),
        Decimal("19.83"),
        Decimal("0.15"),
        Decimal("2.97"),
        Decimal("22.80"),
        "NZD",
        "NZ",
        datetime(2026, 9, 24, 12, 0, tzinfo=timezone.utc),
        datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc),
        datetime(2026, 9, 24, 12, 1, tzinfo=timezone.utc),
    )


class SubscriptionPaymentsTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "bella"

    def mock_connection(self, *, rows=None, row=None):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = rows or []
        cursor.fetchone.return_value = row
        return connection, cursor

    def test_payment_history_requires_login(self):
        response = self.app.test_client().get("/subscription/payments")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

    def test_receipt_requires_login(self):
        response = self.app.test_client().get("/subscription/payments/42/receipt")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

    def test_payment_history_is_scoped_and_newest_first(self):
        connection, cursor = self.mock_connection(rows=[payment_row()])
        with patch(
            "momentum.routes.subscription_payments.get_db",
            return_value=connection,
        ):
            response = self.client.get("/subscription/payments")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Payment history", response.data)
        self.assertIn(b"MOM-20260924120000-ABC123", response.data)
        self.assertIn(b"NZ $22.80", response.data)
        query, values = cursor.execute.call_args_list[0].args
        self.assertIn("WHERE user_id = %s", query)
        self.assertIn("ORDER BY completed_at DESC, payment_id DESC", query)
        self.assertEqual(values, (7,))

    def test_active_premium_replaces_purchase_button_with_status(self):
        connection, cursor = self.mock_connection(rows=[payment_row()])
        cursor.fetchone.return_value = (True,)
        with patch(
            "momentum.routes.subscription_payments.get_db",
            return_value=connection,
        ):
            response = self.client.get("/subscription/payments")

        self.assertIn(b"Premium active", response.data)
        self.assertNotIn(b">Purchase Premium<", response.data)
        query, values = cursor.execute.call_args_list[1].args
        self.assertIn("subscription_tier_at(%s) = 'premium'", query)
        self.assertEqual(values, (7,))

    def test_expired_premium_can_purchase_again(self):
        connection, cursor = self.mock_connection(rows=[payment_row()])
        cursor.fetchone.return_value = (False,)
        with patch(
            "momentum.routes.subscription_payments.get_db",
            return_value=connection,
        ):
            response = self.client.get("/subscription/payments")

        self.assertIn(b">Purchase Premium<", response.data)
        self.assertNotIn(b"Premium active", response.data)

    def test_payment_history_has_a_helpful_empty_state(self):
        connection, _ = self.mock_connection(rows=[])
        with patch(
            "momentum.routes.subscription_payments.get_db",
            return_value=connection,
        ):
            response = self.client.get("/subscription/payments")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"No payments yet", response.data)
        self.assertIn(b"View Premium plans", response.data)

    def test_receipt_shows_immutable_payment_snapshot(self):
        connection, cursor = self.mock_connection(row=payment_row())
        with patch(
            "momentum.routes.subscription_payments.get_db",
            return_value=connection,
        ):
            response = self.client.get("/subscription/payments/42/receipt")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Payment receipt", response.data)
        self.assertIn(b"Quarterly", response.data)
        self.assertIn(b"New Zealand", response.data)
        self.assertIn(b"NZ $19.83", response.data)
        self.assertIn(b"GST (15%)", response.data)
        self.assertIn(b"NZ $2.97", response.data)
        self.assertIn(b"NZ $22.80", response.data)
        self.assertIn(b"Print receipt", response.data)
        query, values = cursor.execute.call_args.args
        self.assertIn("payment_id = %s AND user_id = %s", query)
        self.assertEqual(values, (42, 7))

    def test_user_cannot_view_another_users_receipt(self):
        connection, cursor = self.mock_connection(row=None)
        with patch(
            "momentum.routes.subscription_payments.get_db",
            return_value=connection,
        ):
            response = self.client.get("/subscription/payments/99/receipt")

        self.assertEqual(response.status_code, 404)
        self.assertNotIn(b"Payment receipt", response.data)
        self.assertEqual(cursor.execute.call_args.args[1], (99, 7))

    def test_account_menu_groups_payment_history_under_subscription(self):
        connection, _ = self.mock_connection(rows=[])
        with patch(
            "momentum.routes.subscription_payments.get_db",
            return_value=connection,
        ):
            response = self.client.get("/subscription/payments")
        self.assertIn(b'href="/subscription/manage"', response.data)
        menu = response.data.split(b'account-dropdown', 1)[1].split(b'</ul>', 1)[0]
        self.assertNotIn(b'href="/subscription/payments"', menu)


if __name__ == "__main__":
    unittest.main()
