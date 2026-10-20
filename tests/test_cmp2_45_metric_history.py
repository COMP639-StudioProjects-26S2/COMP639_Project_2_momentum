"""Acceptance tests for CMP2-45 Metric history and productivity rates."""

import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from momentum import create_app
from momentum.services.metric_analysis import history_entry_from_row

METRIC = (11, "Pages written", "pages", "Report output", None, True)


class MetricHistoryTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 7
            browser_session["username"] = "metric.owner"
            browser_session["subscription_status"] = "premium"

    @staticmethod
    def database(tier="premium", fetchall_values=None):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (tier,)
        cursor.fetchall.side_effect = fetchall_values or [[]]
        return connection, cursor

    @staticmethod
    def history_row(value="12", start_hour=9, end_hour=11):
        nz = ZoneInfo("Pacific/Auckland")
        return (
            81,
            datetime(2026, 10, 6, start_hour, 0, tzinfo=nz),
            datetime(2026, 10, 6, end_hour, 0, tzinfo=nz),
            22,
            "Planning Report",
            "Draft findings",
            value,
        )

    def test_user_selects_own_metric_and_sees_live_rate_fields(self):
        connection, cursor = self.database(
            fetchall_values=[[METRIC], [self.history_row()]]
        )
        with patch("momentum.routes.metrics.get_db", return_value=connection):
            response = self.client.get("/metrics/history?metric_id=11")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"06 Oct 2026", response.data)
        self.assertIn(b"Planning Report", response.data)
        self.assertIn(b"Draft findings", response.data)
        self.assertIn(b"12 pages", response.data)
        self.assertIn(b"2.00 hours", response.data)
        self.assertIn(b"6.00", response.data)
        self.assertIn(b"Back to My Metrics", response.data)
        self.assertIn(b'aria-label="Return to My Metrics"', response.data)
        self.assertNotIn(b"Metric selection", response.data)
        self.assertNotIn(b"Recorded results, newest first", response.data)
        self.assertNotIn(b"Tracked time", response.data)
        self.assertNotIn(b"Average rate", response.data)
        self.assertNotIn(b"Rate = quantity", response.data)
        self.assertLess(
            response.data.index(b"Pages written"), response.data.index(b"Entries")
        )
        self.assertLess(
            response.data.index(b"Entries"), response.data.index(b"Total output")
        )
        self.assertLess(
            response.data.index(b"Total output"), response.data.index(b"<table")
        )
        self.assertNotIn(b'aria-label="Breadcrumb"', response.data)
        history_query, parameters = cursor.execute.call_args_list[-1].args
        self.assertIn("md.user_id = %s", history_query)
        self.assertIn("te.user_id = %s", history_query)
        self.assertIn("ORDER BY te.start_timestamp DESC", history_query)
        self.assertEqual(parameters, (11, 7, 7))

    def test_rate_is_recalculated_when_value_or_duration_changes(self):
        original = history_entry_from_row(self.history_row(value="12"), "pages")
        edited_value = history_entry_from_row(self.history_row(value="16"), "pages")
        edited_time = history_entry_from_row(
            self.history_row(value="12", end_hour=13), "pages"
        )
        self.assertEqual(original["rate"], "6.00")
        self.assertEqual(edited_value["rate"], "8.00")
        self.assertEqual(edited_time["rate"], "3.00")

    def test_another_users_metric_id_is_hidden(self):
        connection, cursor = self.database(fetchall_values=[[METRIC]])
        with patch("momentum.routes.metrics.get_db", return_value=connection):
            response = self.client.get("/metrics/history?metric_id=99")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(cursor.fetchall.call_count, 1)

    def test_free_or_expired_user_cannot_access_history(self):
        connection, cursor = self.database(tier="free")
        with patch("momentum.routes.metrics.get_db", return_value=connection):
            response = self.client.get("/metrics/history")
        self.assertEqual(response.status_code, 403)
        cursor.fetchall.assert_not_called()

    def test_metric_without_values_has_clear_empty_state(self):
        connection, _cursor = self.database(fetchall_values=[[METRIC], []])
        with patch("momentum.routes.metrics.get_db", return_value=connection):
            response = self.client.get("/metrics/history?metric_id=11")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"No recorded data for this Metric", response.data)
        self.assertIn(b"Record a Time Entry", response.data)

    def test_user_without_metrics_has_create_metric_empty_state(self):
        connection, _cursor = self.database(fetchall_values=[[]])
        with patch("momentum.routes.metrics.get_db", return_value=connection):
            response = self.client.get("/metrics/history")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Create a Metric to start measuring", response.data)


if __name__ == "__main__":
    unittest.main()
