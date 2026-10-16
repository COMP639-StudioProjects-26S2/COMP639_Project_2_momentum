import unittest
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import MagicMock, patch

import psycopg2

from momentum import create_app


CURRENT_END = datetime(2026, 11, 23, tzinfo=timezone.utc)
RENEWED_END = datetime(2027, 2, 23, tzinfo=timezone.utc)
PLAN = {
    "plan_code": "quarterly",
    "period_months": 3,
    "discount_percent": Decimal("10.00"),
    "price_excluding_gst": Decimal("18.78"),
    "price_including_gst": Decimal("21.60"),
    "currency": "NZD",
}


class SubscriptionRenewalTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as state:
            state["user_id"] = 7
            state["username"] = "andy"
            state["subscription_status"] = "premium"
            state["subscription_expires_at"] = CURRENT_END.isoformat()
        self.current = {
            "plan_code": "quarterly",
            "period_ends_at": CURRENT_END,
            "cancel_requested_at": None,
        }
        self.valid_form = {
            "plan_code": "quarterly",
            "card_number": "4111-1111-1111-1111",
            "expiry_date": "01/2030",
            "cvv": "000",
            "billing_address": "1 Fictional Street, Lincoln",
            "billing_country": "NZ",
        }

    @staticmethod
    def connection():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def make_token(self, **updates):
        payload = {
            "user_id": 7,
            "plan_code": "quarterly",
            "billing_country": "NZ",
            "idempotency_key": "b" * 32,
        }
        payload.update(updates)
        with self.app.app_context():
            from momentum.routes.subscription_purchase import renewal_serializer

            return renewal_serializer().dumps(payload)

    def test_login_is_required(self):
        response = self.app.test_client().get("/subscription/renew")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

    def test_only_an_active_premium_subscription_can_open_renewal(self):
        connection, _ = self.connection()
        with patch(
            "momentum.routes.subscription_purchase.get_db",
            return_value=connection,
        ), patch(
            "momentum.routes.subscription_purchase.fetch_active_premium",
            return_value=None,
        ):
            response = self.client.get("/subscription/renew")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/subscription/manage")

    def test_get_preselects_current_plan_and_shows_current_end(self):
        connection, _ = self.connection()
        with patch(
            "momentum.routes.subscription_purchase.get_db",
            return_value=connection,
        ), patch(
            "momentum.routes.subscription_purchase.fetch_active_premium",
            return_value=self.current,
        ), patch(
            "momentum.routes.subscription_purchase.fetch_plans",
            return_value=[PLAN],
        ):
            response = self.client.get("/subscription/renew")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Renew your plan", response.data)
        self.assertIn(b"23 Nov 2026", response.data)
        self.assertIn(b'value="quarterly" checked', response.data)

    def test_review_uses_server_plan_and_projects_extension(self):
        connection, _ = self.connection()
        with patch(
            "momentum.routes.subscription_purchase.get_db",
            return_value=connection,
        ), patch(
            "momentum.routes.subscription_purchase.fetch_active_premium",
            return_value=self.current,
        ), patch(
            "momentum.routes.subscription_purchase.fetch_plan",
            return_value=PLAN,
        ), patch(
            "momentum.routes.subscription_purchase.projected_renewal_end",
            return_value=RENEWED_END,
        ):
            response = self.client.post(
                "/subscription/renew",
                data=self.valid_form | {"total_paid": "0.01"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Current access ends", response.data)
        self.assertIn(b"23 Nov 2026", response.data)
        self.assertIn(b"Renewed access ends", response.data)
        self.assertIn(b"23 Feb 2027", response.data)
        self.assertIn(b"NZ $21.60", response.data)
        self.assertNotIn(b"4111-1111-1111-1111", response.data)

    def test_confirmation_calls_atomic_renewal_without_card_fields(self):
        connection, cursor = self.connection()
        receipt = (
            42,
            "MOM-RENEW",
            "quarterly",
            3,
            Decimal("18.78"),
            Decimal("2.82"),
            Decimal("21.60"),
            "NZD",
            "NZ",
            CURRENT_END,
            RENEWED_END,
        )
        cursor.fetchone.side_effect = [(42,), receipt]
        with patch(
            "momentum.routes.subscription_purchase.get_db",
            return_value=connection,
        ):
            response = self.client.post(
                "/subscription/renew/confirm",
                data={"confirmation_token": self.make_token()},
            )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/subscription/renew/success/42", response.headers["Location"])
        query, values = cursor.execute.call_args_list[0].args
        self.assertIn("complete_simulated_subscription_renewal", query)
        self.assertEqual(values[0:3], (7, "quarterly", "NZ"))
        self.assertEqual(len(values), 5)
        self.assertEqual(values[4], "b" * 32)
        connection.commit.assert_called_once()
        with self.client.session_transaction() as state:
            self.assertEqual(state["subscription_expires_at"], RENEWED_END.isoformat())

    def test_repeated_confirmation_reuses_the_same_idempotency_key(self):
        connection, cursor = self.connection()
        receipt = (
            42, "MOM-RENEW", "quarterly", 3, Decimal("18.78"),
            Decimal("2.82"), Decimal("21.60"), "NZD", "NZ",
            CURRENT_END, RENEWED_END,
        )
        cursor.fetchone.side_effect = [(42,), receipt, (42,), receipt]
        token = self.make_token()
        with patch(
            "momentum.routes.subscription_purchase.get_db",
            return_value=connection,
        ):
            first = self.client.post(
                "/subscription/renew/confirm", data={"confirmation_token": token}
            )
            second = self.client.post(
                "/subscription/renew/confirm", data={"confirmation_token": token}
            )
        self.assertEqual(first.headers["Location"], second.headers["Location"])
        renewal_calls = [
            call.args[1]
            for call in cursor.execute.call_args_list
            if "complete_simulated_subscription_renewal" in call.args[0]
        ]
        self.assertEqual(renewal_calls[0][4], renewal_calls[1][4])

    def test_database_failure_rolls_back_without_changing_subscription(self):
        connection, cursor = self.connection()
        cursor.execute.side_effect = psycopg2.DatabaseError("simulated failure")
        with patch(
            "momentum.routes.subscription_purchase.get_db",
            return_value=connection,
        ):
            response = self.client.post(
                "/subscription/renew/confirm",
                data={"confirmation_token": self.make_token()},
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/subscription/renew")
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()

    def test_success_page_identifies_the_renewal_period(self):
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (
            "MOM-RENEW",
            "quarterly",
            3,
            Decimal("21.60"),
            "NZD",
            CURRENT_END,
            RENEWED_END,
        )
        with patch(
            "momentum.routes.subscription_purchase.get_db",
            return_value=connection,
        ):
            response = self.client.get("/subscription/renew/success/42")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Premium renewal confirmed", response.data)
        self.assertIn(b"Renewal begins", response.data)
        self.assertIn(b"Renewed access ends", response.data)


if __name__ == "__main__":
    unittest.main()
