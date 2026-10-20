import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

from momentum import create_app
from momentum.repositories.subscriptions import fetch_plans as fetch_available_plans

PLAN_ROWS = [
    ("monthly", 1, Decimal("0.00"), Decimal("6.96"), Decimal("8.00"), "NZD"),
    ("quarterly", 3, Decimal("10.00"), Decimal("18.78"), Decimal("21.60"), "NZD"),
    ("annual", 12, Decimal("25.00"), Decimal("62.61"), Decimal("72.00"), "NZD"),
]


class SubscriptionPlansTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()

    @staticmethod
    def connection_with_plans(rows=PLAN_ROWS, selected_plan_available=True):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = rows
        cursor.fetchone.return_value = (1,) if selected_plan_available else None
        return connection, cursor

    def sign_in(self):
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "andy"

    def test_page_shows_all_plans_approved_prices_and_discounts(self):
        connection, _ = self.connection_with_plans()
        with patch(
            "momentum.routes.subscription_plans.get_db",
            return_value=connection,
        ):
            response = self.client.get("/subscription/plans")

        self.assertEqual(response.status_code, 200)
        for text in (
            b"Free Trial",
            b"Monthly",
            b"Quarterly",
            b"Annual",
            b"NZ $8.00",
            b"NZ $21.60",
            b"NZ $72.00",
            b"10% discount",
            b"25% discount",
        ):
            self.assertIn(text, response.data)

    def test_page_explains_free_premium_and_new_zealand_gst(self):
        connection, _ = self.connection_with_plans()
        with patch(
            "momentum.routes.subscription_plans.get_db",
            return_value=connection,
        ):
            response = self.client.get("/subscription/plans")

        self.assertIn(b"Compare plans", response.data)
        self.assertIn(b"Up to 5", response.data)
        self.assertIn(b"One calendar month", response.data)
        self.assertIn(b"Unlimited", response.data)
        self.assertIn(b"include 15% GST", response.data)

    def test_page_compares_current_premium_feature_groups(self):
        connection, _ = self.connection_with_plans()
        with patch(
            "momentum.routes.subscription_plans.get_db",
            return_value=connection,
        ):
            response = self.client.get("/subscription/plans")

        for feature in (
            b"Tasks and work sessions",
            b"Nested projects and labels",
            b"Custom reports and printable timesheets",
            b"Metrics, history and estimates",
            b"AI estimate explanations",
            b"Goals, streaks and achievements",
        ):
            self.assertIn(feature, response.data)

    def test_feature_previews_are_accessible_and_use_demo_images(self):
        connection, _ = self.connection_with_plans()
        with patch(
            "momentum.routes.subscription_plans.get_db",
            return_value=connection,
        ):
            response = self.client.get("/subscription/plans")

        self.assertIn(b'class="feature-preview-trigger"', response.data)
        self.assertIn(b'aria-controls="plan-feature-preview"', response.data)
        self.assertIn(b'aria-expanded="false"', response.data)
        self.assertIn(b"images/plan-previews/task-work.svg", response.data)
        self.assertIn(b"images/plan-previews/metrics.svg", response.data)
        self.assertIn(b"js/plan-comparison.js", response.data)

    def test_guest_is_asked_to_log_in_or_register(self):
        connection, _ = self.connection_with_plans()
        with patch(
            "momentum.routes.subscription_plans.get_db",
            return_value=connection,
        ):
            response = self.client.get("/subscription/plans")

        self.assertIn(b"Log in", response.data)
        self.assertIn(b"Register", response.data)

    def test_guest_cannot_submit_a_plan_directly(self):
        response = self.client.post(
            "/subscription/plans/select",
            data={"plan_code": "monthly"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

    def test_signed_in_user_can_continue_to_paid_purchase(self):
        self.sign_in()
        connection, _ = self.connection_with_plans()
        with patch(
            "momentum.routes.subscription_plans.get_db",
            return_value=connection,
        ):
            response = self.client.post(
                "/subscription/plans/select",
                data={"plan_code": "quarterly"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"],
            "/subscription/purchase?plan_code=quarterly",
        )

    def test_signed_in_user_can_continue_to_free_trial(self):
        self.sign_in()
        with patch("momentum.routes.subscription_plans.get_db") as get_db:
            response = self.client.post(
                "/subscription/plans/select",
                data={"plan_code": "free_trial"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/subscription/trial")
        get_db.assert_not_called()

    def test_invalid_or_unavailable_paid_plan_does_not_continue(self):
        self.sign_in()

        invalid = self.client.post(
            "/subscription/plans/select",
            data={"plan_code": "lifetime"},
        )
        self.assertEqual(invalid.headers["Location"], "/subscription/plans")

        connection, _ = self.connection_with_plans(selected_plan_available=False)
        with patch(
            "momentum.routes.subscription_plans.get_db",
            return_value=connection,
        ):
            unavailable = self.client.post(
                "/subscription/plans/select",
                data={"plan_code": "annual"},
            )
        self.assertEqual(unavailable.headers["Location"], "/subscription/plans")

    def test_pricing_navigation_opens_the_plans_page(self):
        self.sign_in()
        connection, _ = self.connection_with_plans()
        with patch(
            "momentum.routes.subscription_plans.get_db",
            return_value=connection,
        ):
            response = self.client.get("/subscription/plans")

        self.assertIn(b'href="/subscription/plans"', response.data)
        self.assertIn(b">Pricing</a>", response.data)

    def test_selected_plan_is_preselected_on_purchase_page(self):
        self.sign_in()
        plans_connection, _ = self.connection_with_plans()
        purchase_connection = MagicMock()
        purchase_cursor = purchase_connection.cursor.return_value.__enter__.return_value
        purchase_cursor.fetchall.return_value = PLAN_ROWS

        with (
            patch(
                "momentum.routes.subscription_plans.get_db",
                return_value=plans_connection,
            ),
            patch(
                "momentum.routes.subscription_purchase.get_db",
                return_value=purchase_connection,
            ),
        ):
            response = self.client.post(
                "/subscription/plans/select",
                data={"plan_code": "quarterly"},
                follow_redirects=True,
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'value="quarterly" checked', response.data)

    def test_query_only_returns_available_paid_plans_in_period_order(self):
        cursor = MagicMock()
        cursor.fetchall.return_value = PLAN_ROWS

        plans = fetch_available_plans(cursor)

        query, values = cursor.execute.call_args.args
        self.assertIn("WHERE is_available", query)
        self.assertIn("ORDER BY period_months", query)
        self.assertEqual(values, (["monthly", "quarterly", "annual"],))
        self.assertEqual([plan["plan_code"] for plan in plans], list(values[0]))


if __name__ == "__main__":
    unittest.main()
