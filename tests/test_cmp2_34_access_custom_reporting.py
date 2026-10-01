"""Acceptance tests for CMP2-34 Custom Reporting access."""

import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app


class CustomReportingAccessTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()

    def sign_in(self):
        with self.client.session_transaction() as session:
            session["user_id"] = 42
            session["username"] = "reporter"

    @staticmethod
    def tier_connection(tier):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (tier,)
        return connection

    def test_active_trial_user_can_open_custom_reporting(self):
        self.sign_in()
        with patch(
            "momentum.routes.reports.get_db",
            return_value=self.tier_connection("trial"),
        ):
            response = self.client.get("/reports/custom")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Custom Reporting is available", response.data)
        self.assertIn(b"Trial", response.data)

    def test_active_premium_user_can_open_custom_reporting(self):
        self.sign_in()
        with patch(
            "momentum.routes.reports.get_db",
            return_value=self.tier_connection("premium"),
        ):
            response = self.client.get("/reports/custom")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Premium", response.data)

    def test_free_and_expired_users_see_an_upgrade_gate_on_direct_request(self):
        self.sign_in()
        for tier in ("free", None):
            with self.subTest(tier=tier), patch(
                "momentum.routes.reports.get_db",
                return_value=self.tier_connection(tier),
            ):
                response = self.client.get("/reports/custom")

            self.assertEqual(response.status_code, 200)
            self.assertIn(b"Custom Reporting is locked", response.data)
            self.assertIn(b"Free accounts cannot use Custom Reporting", response.data)
            self.assertIn(b' href="/subscription/plans"', response.data)
            self.assertNotIn(b"Custom Reporting is available", response.data)

    def test_anonymous_user_is_sent_to_login(self):
        response = self.client.get("/reports/custom")

        self.assertEqual(response.status_code, 302)
        self.assertIn("/login?next=/reports/custom", response.headers["Location"])

    def test_original_fixed_csv_routes_remain_registered(self):
        rules = {rule.rule for rule in self.app.url_map.iter_rules()}

        self.assertIn("/reports/export", rules)
        self.assertIn("/timesheet/export", rules)
        self.assertIn("/reports/custom", rules)


if __name__ == "__main__":
    unittest.main()
