"""Acceptance tests for CMP2-43 personal Metric definition management."""

import unittest
from unittest.mock import MagicMock, patch

import psycopg2

from momentum import create_app
from momentum.services.metric_analysis import validate_metric_form

ACTIVE_METRIC = (11, "Pages written", "pages", "Report output", None, False)
USED_METRIC = (12, "Bugs fixed", "bugs", None, None, True)
ARCHIVED_METRIC = (
    13,
    "Calls completed",
    "calls",
    "Historical sales calls",
    "2026-10-01T00:00:00+13:00",
    True,
)


class ManageMetricsTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()

    def sign_in(self, user_id=7, tier="premium"):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = user_id
            browser_session["username"] = "metric.owner"
            browser_session["subscription_status"] = tier

    @staticmethod
    def connection(tier="premium", rows=None, fetchone_values=None):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        if fetchone_values is None:
            cursor.fetchone.return_value = (tier,)
        else:
            cursor.fetchone.side_effect = fetchone_values
        cursor.fetchall.return_value = rows or []
        cursor.rowcount = 1
        return connection, cursor

    def test_anonymous_user_must_log_in(self):
        response = self.client.get("/metrics/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login?next=/metrics/")

    def test_list_shows_only_signed_in_users_active_and_archived_metrics(self):
        self.sign_in()
        connection, cursor = self.connection(rows=[ACTIVE_METRIC, ARCHIVED_METRIC])
        with patch("momentum.routes.metrics.get_db", return_value=connection):
            response = self.client.get("/metrics/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Pages written", response.data)
        self.assertIn(b"Calls completed", response.data)
        self.assertIn(b"Archived", response.data)
        list_query, parameters = cursor.execute.call_args_list[1].args
        self.assertIn("WHERE md.user_id = %s", list_query)
        self.assertEqual(parameters, (7,))

    def test_trial_or_premium_user_can_create_a_normalized_metric(self):
        for tier in ("trial", "premium"):
            with self.subTest(tier=tier):
                self.sign_in(tier=tier)
                connection, cursor = self.connection(tier=tier)
                with patch("momentum.routes.metrics.get_db", return_value=connection):
                    response = self.client.post(
                        "/metrics/new",
                        data={
                            "name": "  Pages written  ",
                            "unit": " pages ",
                            "description": "  Report output  ",
                        },
                    )

                self.assertEqual(response.status_code, 302)
                insert_call = next(
                    call
                    for call in cursor.execute.call_args_list
                    if "INSERT INTO metric_definitions" in call.args[0]
                )
                self.assertEqual(
                    insert_call.args[1],
                    (7, "Pages written", "pages", "Report output"),
                )
                connection.commit.assert_called_once()

    def test_blank_and_overlong_values_have_clear_validation_errors(self):
        values, errors = validate_metric_form(
            {"name": " ", "unit": "x" * 41, "description": "x" * 1001}
        )
        self.assertEqual(values["name"], "")
        self.assertIn("Metric name is required.", errors)
        self.assertIn("Unit must be 40 characters or fewer.", errors)
        self.assertIn("Description must be 1,000 characters or fewer.", errors)

    def test_case_insensitive_duplicate_returns_a_clear_error(self):
        self.sign_in()
        connection, cursor = self.connection()

        def execute(query, values=None):
            if "INSERT INTO metric_definitions" in query:
                raise psycopg2.IntegrityError("duplicate name")

        cursor.execute.side_effect = execute
        with patch("momentum.routes.metrics.get_db", return_value=connection):
            response = self.client.post(
                "/metrics/new",
                data={"name": "pages WRITTEN", "unit": "pages"},
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"already have a Metric with that name", response.data)
        connection.rollback.assert_called_once()

    def test_user_can_edit_only_their_own_active_metric(self):
        self.sign_in()
        connection, cursor = self.connection(
            fetchone_values=[ACTIVE_METRIC, ("premium",), ("premium",)]
        )
        with patch("momentum.routes.metrics.get_db", return_value=connection):
            response = self.client.post(
                "/metrics/11/edit",
                data={"name": "Pages drafted", "unit": "pages", "description": ""},
            )

        self.assertEqual(response.status_code, 302)
        update_call = next(
            call
            for call in cursor.execute.call_args_list
            if "UPDATE metric_definitions" in call.args[0]
        )
        self.assertIn("user_id = %s", update_call.args[0])
        self.assertEqual(update_call.args[1][-2:], (11, 7))
        connection.commit.assert_called_once()

        other_connection, other_cursor = self.connection(fetchone_values=[None])
        with patch("momentum.routes.metrics.get_db", return_value=other_connection):
            response = self.client.get("/metrics/99/edit")
        self.assertEqual(response.status_code, 404)
        first_query, parameters = other_cursor.execute.call_args_list[0].args
        self.assertIn("md.user_id = %s", first_query)
        self.assertEqual(parameters, (99, 7))

    def test_used_metric_is_archived_instead_of_deleted(self):
        self.sign_in()
        connection, cursor = self.connection(
            fetchone_values=[USED_METRIC, ("premium",)]
        )
        with patch("momentum.routes.metrics.get_db", return_value=connection):
            response = self.client.post("/metrics/12/remove")

        self.assertEqual(response.status_code, 302)
        mutation = cursor.execute.call_args_list[-1]
        self.assertIn("SET archived_at = CURRENT_TIMESTAMP", mutation.args[0])
        self.assertNotIn("DELETE FROM metric_definitions", mutation.args[0])
        connection.commit.assert_called_once()

    def test_unused_metric_can_be_permanently_deleted(self):
        self.sign_in()
        connection, cursor = self.connection(
            fetchone_values=[ACTIVE_METRIC, ("premium",)]
        )
        with patch("momentum.routes.metrics.get_db", return_value=connection):
            response = self.client.post("/metrics/11/remove")

        self.assertEqual(response.status_code, 302)
        query, parameters = cursor.execute.call_args_list[-1].args
        self.assertIn("DELETE FROM metric_definitions", query)
        self.assertEqual(parameters, (11, 7))

    def test_free_or_expired_user_can_view_history_but_cannot_manage_metrics(self):
        self.sign_in(tier="free")
        view_connection, _cursor = self.connection(
            tier="free", rows=[ACTIVE_METRIC, ARCHIVED_METRIC]
        )
        with patch("momentum.routes.metrics.get_db", return_value=view_connection):
            response = self.client.get("/metrics/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Pages written", response.data)
        self.assertIn(b"Metric management is locked", response.data)
        self.assertNotIn(b"Create metric</a>", response.data)

        write_connection, write_cursor = self.connection(tier="free")
        with patch("momentum.routes.metrics.get_db", return_value=write_connection):
            response = self.client.post(
                "/metrics/new",
                data={"name": "Blocked", "unit": "items"},
            )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            any(
                "INSERT INTO metric_definitions" in call.args[0]
                for call in write_cursor.execute.call_args_list
            )
        )

    def test_account_menu_links_to_my_metrics(self):
        self.sign_in()
        connection, _cursor = self.connection(rows=[])
        with patch("momentum.routes.metrics.get_db", return_value=connection):
            response = self.client.get("/metrics/")
        self.assertIn(b'href="/metrics/"', response.data)
        self.assertIn(b">My metrics</a>", response.data)


if __name__ == "__main__":
    unittest.main()
