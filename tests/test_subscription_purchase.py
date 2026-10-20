import unittest
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import MagicMock, patch

import psycopg2

from momentum import create_app
from momentum.services.checkout import price_summary, validate_checkout

PLAN = {
    "plan_code": "monthly",
    "period_months": 1,
    "discount_percent": Decimal("0.00"),
    "price_excluding_gst": Decimal("6.96"),
    "price_including_gst": Decimal("8.00"),
    "currency": "NZD",
}


class SubscriptionPurchaseTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "bella"
        self.valid_form = {
            "plan_code": "monthly",
            "card_number": "4111-1111-1111-1111",
            "expiry_date": "01/2030",
            "cvv": "000",
            "billing_address": "1 Fictional Street, Lincoln",
            "billing_country": "NZ",
        }

    def test_login_is_required(self):
        client = self.app.test_client()
        response = client.get("/subscription/purchase")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

    def test_get_preselects_plan_from_query_string(self):
        with patch(
            "momentum.routes.subscription_purchase.load_checkout_page",
            return_value=("checkout", 200),
        ) as load_checkout_page:
            response = self.client.get("/subscription/purchase?plan_code=quarterly")

        self.assertEqual(response.status_code, 200)
        load_checkout_page.assert_called_once_with(
            {"plan_code": "quarterly", "billing_country": "NZ"}
        )

    def test_validates_required_and_malformed_fields_without_database_access(self):
        with patch("momentum.routes.subscription_purchase.get_db") as get_db:
            response = self.client.post(
                "/subscription/purchase",
                data={
                    "plan_code": "weekly",
                    "card_number": "123",
                    "expiry_date": "13/20",
                    "cvv": "x",
                    "billing_address": "",
                    "billing_country": "XX",
                },
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Select a Monthly, Quarterly, or Annual plan", response.data)
        self.assertIn(
            b"fictional card number containing 12 to 19 digits", response.data
        )
        self.assertIn(b"expiry date as MM/YYYY", response.data)
        self.assertIn(b"fictional 3- or 4-digit CVV", response.data)
        self.assertIn(b"Enter a billing address", response.data)
        get_db.assert_called_once()  # Rendering reloads authoritative plans only.

    def test_expired_card_is_rejected(self):
        _, errors = validate_checkout(
            self.valid_form | {"expiry_date": "08/2026"},
            today=date(2026, 9, 23),
        )
        self.assertIn("Enter an expiry date that has not passed.", errors)

    def test_unformatted_sixteen_digit_card_number_is_accepted(self):
        _, errors = validate_checkout(
            self.valid_form | {"card_number": "0000000000000000"},
            today=date(2026, 9, 23),
        )
        self.assertNotIn(
            "Enter a fictional card number containing 12 to 19 digits.", errors
        )

    def test_nineteen_digit_fictional_card_number_is_accepted(self):
        _, errors = validate_checkout(
            self.valid_form | {"card_number": "1234567890123456789"},
            today=date(2026, 9, 23),
        )
        self.assertNotIn(
            "Enter a fictional card number containing 12 to 19 digits.", errors
        )

    def test_sensitive_fields_are_never_redisplayed_after_error(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        with patch(
            "momentum.routes.subscription_purchase.get_db", return_value=connection
        ):
            response = self.client.post(
                "/subscription/purchase",
                data=self.valid_form | {"billing_address": ""},
            )
        self.assertNotIn(b"4111-1111-1111-1111", response.data)
        self.assertNotIn(b'value="000"', response.data)

    def test_nz_uses_gst_inclusive_database_price(self):
        pricing = price_summary(PLAN, "NZ")
        self.assertEqual(pricing["price_excluding_gst"], Decimal("6.96"))
        self.assertEqual(pricing["gst_amount"], Decimal("1.04"))
        self.assertEqual(pricing["total"], Decimal("8.00"))

    def test_non_nz_uses_gst_exclusive_database_price(self):
        pricing = price_summary(PLAN, "AU")
        self.assertEqual(pricing["gst_amount"], Decimal("0.00"))
        self.assertEqual(pricing["total"], Decimal("6.96"))

    def test_review_shows_server_price_and_not_card_data(self):
        with (
            patch(
                "momentum.routes.subscription_purchase.fetch_plan", return_value=PLAN
            ),
            patch(
                "momentum.routes.subscription_purchase.get_db", return_value=MagicMock()
            ),
        ):
            response = self.client.post(
                "/subscription/purchase",
                data=self.valid_form | {"total_paid": "0.01", "gst_amount": "0.00"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Price excluding GST", response.data)
        self.assertIn(b"NZ $1.04", response.data)
        self.assertIn(b"NZ $8.00", response.data)
        self.assertNotIn(b"4111-1111-1111-1111", response.data)
        self.assertNotIn(b'value="000"', response.data)

    def make_confirmation_token(self, **updates):
        payload = {
            "user_id": 7,
            "plan_code": "monthly",
            "billing_country": "NZ",
            "idempotency_key": "a" * 32,
        }
        payload.update(updates)
        with self.app.app_context():
            from momentum.routes.subscription_purchase import confirmation_serializer

            return confirmation_serializer().dumps(payload)

    def test_tampered_confirmation_is_rejected_without_database_access(self):
        token = self.make_confirmation_token() + "tampered"
        with patch("momentum.routes.subscription_purchase.get_db") as get_db:
            response = self.client.post(
                "/subscription/purchase/confirm",
                data={"confirmation_token": token},
            )
        self.assertEqual(response.status_code, 302)
        get_db.assert_not_called()

    def test_confirmation_calls_atomic_database_function_with_no_card_fields(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [
            (42,),
            (
                42,
                "MOM-REF",
                "monthly",
                1,
                Decimal("6.96"),
                Decimal("1.04"),
                Decimal("8.00"),
                "NZD",
                "NZ",
                datetime(2026, 9, 23, tzinfo=timezone.utc),
                datetime(2026, 10, 23, tzinfo=timezone.utc),
            ),
        ]
        token = self.make_confirmation_token()
        with patch(
            "momentum.routes.subscription_purchase.get_db", return_value=connection
        ):
            response = self.client.post(
                "/subscription/purchase/confirm",
                data={"confirmation_token": token},
            )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/subscription/purchase/success/42", response.headers["Location"])
        first_query, first_values = cursor.execute.call_args_list[0].args
        self.assertIn("complete_simulated_subscription_purchase", first_query)
        self.assertEqual(first_values[0:3], (7, "monthly", "NZ"))
        self.assertEqual(len(first_values), 5)
        self.assertRegex(first_values[3], r"^MOM-\d{14}-[0-9A-F]{12}$")
        self.assertEqual(first_values[4], "a" * 32)
        connection.commit.assert_called_once()

    def test_processing_failure_rolls_back_and_creates_no_success(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.execute.side_effect = psycopg2.DatabaseError("simulated failure")
        token = self.make_confirmation_token()
        with patch(
            "momentum.routes.subscription_purchase.get_db", return_value=connection
        ):
            response = self.client.post(
                "/subscription/purchase/confirm",
                data={"confirmation_token": token},
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/subscription/purchase")
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()

    def test_second_active_subscription_has_a_clear_message(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.execute.side_effect = psycopg2.DatabaseError(
            "An active Premium period already exists"
        )
        token = self.make_confirmation_token()
        with patch(
            "momentum.routes.subscription_purchase.get_db", return_value=connection
        ):
            response = self.client.post(
                "/subscription/purchase/confirm",
                data={"confirmation_token": token},
            )
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as session:
            messages = [message for _, message in session.get("_flashes", [])]
        self.assertTrue(
            any(
                "already has an active Premium subscription" in message
                for message in messages
            )
        )
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()

    def test_confirmation_token_reuses_stable_idempotency_key(self):
        token = self.make_confirmation_token()
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        receipt = (
            42,
            "MOM-ORIGINAL",
            "monthly",
            1,
            Decimal("6.96"),
            Decimal("1.04"),
            Decimal("8.00"),
            "NZD",
            "NZ",
            datetime.now(timezone.utc),
            datetime.now(timezone.utc),
        )
        cursor.fetchone.side_effect = [(42,), receipt, (42,), receipt]
        with patch(
            "momentum.routes.subscription_purchase.get_db", return_value=connection
        ):
            first = self.client.post(
                "/subscription/purchase/confirm", data={"confirmation_token": token}
            )
            second = self.client.post(
                "/subscription/purchase/confirm", data={"confirmation_token": token}
            )
        self.assertEqual(first.headers["Location"], second.headers["Location"])
        purchase_calls = [
            call.args[1]
            for call in cursor.execute.call_args_list
            if "complete_simulated_subscription_purchase" in call.args[0]
        ]
        self.assertEqual(purchase_calls[0][4], purchase_calls[1][4])


if __name__ == "__main__":
    unittest.main()
