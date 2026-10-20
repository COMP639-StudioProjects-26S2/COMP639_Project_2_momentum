"""Acceptance tests for CMP2-46 historical duration estimates."""

import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from werkzeug.datastructures import MultiDict

from momentum import create_app
from momentum.services.metric_analysis import (
    build_productivity_chart,
    calculate_duration_estimates,
    validate_estimator_form,
)

METRIC = (11, "Pages written", "pages", "Report output", None, True)


class DurationEstimatorCalculationTests(unittest.TestCase):
    def test_target_must_be_a_positive_finite_number(self):
        for target, message in (
            ("", "Enter a target quantity."),
            ("0", "greater than zero"),
            ("-5", "greater than zero"),
            ("invalid", "valid positive"),
            ("NaN", "greater than zero"),
        ):
            with self.subTest(target=target):
                _values, _quantity, errors = validate_estimator_form(
                    MultiDict(
                        {
                            "metric_id": "11",
                            "target_quantity": target,
                            "history_range": "latest10",
                        }
                    )
                )
                self.assertTrue(any(message in error for error in errors))

    def test_best_average_and_worst_use_rate_statistics(self):
        start = datetime(2026, 10, 1, 9, 0, tzinfo=ZoneInfo("Pacific/Auckland"))
        rows = [
            ("10", start, start + timedelta(hours=1)),  # 10 pages/hour
            ("10", start, start + timedelta(hours=2)),  # 5 pages/hour
            ("10", start, start + timedelta(hours=4)),  # 2.5 pages/hour
        ]
        estimates = calculate_duration_estimates(rows, Decimal("30"))

        self.assertEqual(
            [item["label"] for item in estimates], ["Best", "Average", "Worst"]
        )
        self.assertEqual(estimates[0]["hours"], Decimal("3"))
        self.assertEqual(
            estimates[1]["hours"].quantize(Decimal("0.01")), Decimal("5.14")
        )
        self.assertEqual(estimates[2]["hours"], Decimal("12"))

    def test_one_valid_record_returns_one_labelled_estimate(self):
        start = datetime(2026, 10, 1, 9, 0)
        estimates = calculate_duration_estimates(
            [("8", start, start + timedelta(hours=2))],
            Decimal("12"),
        )
        self.assertEqual(len(estimates), 1)
        self.assertEqual(estimates[0]["label"], "Estimate")
        self.assertEqual(estimates[0]["hours_text"], "3.00")

    def test_chart_orders_selected_history_from_oldest_to_newest(self):
        older = datetime(2026, 9, 1, 9, 0, tzinfo=ZoneInfo("Pacific/Auckland"))
        newer = datetime(2026, 10, 1, 9, 0, tzinfo=ZoneInfo("Pacific/Auckland"))
        # Database rows arrive newest first; the chart reverses them for time flow.
        chart = build_productivity_chart(
            [
                ("12", newer, newer + timedelta(hours=2)),
                ("8", older, older + timedelta(hours=2)),
            ]
        )
        self.assertEqual(chart["first_date"], "01 Sep 2026")
        self.assertEqual(chart["last_date"], "01 Oct 2026")
        self.assertEqual(
            [point["rate_text"] for point in chart["points"]],
            ["4.00", "6.00"],
        )


class DurationEstimatorRouteTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 7
            browser_session["username"] = "metric.owner"
            browser_session["subscription_status"] = "premium"
        self.start = datetime(2026, 10, 1, 9, 0, tzinfo=ZoneInfo("Pacific/Auckland"))

    @staticmethod
    def database(tier="premium", fetchall_values=None):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (tier,)
        cursor.fetchall.side_effect = fetchall_values or [[]]
        return connection, cursor

    def test_default_uses_latest_ten_current_user_records(self):
        rows = [
            ("10", self.start, self.start + timedelta(hours=1)),
            ("10", self.start, self.start + timedelta(hours=2)),
        ]
        connection, cursor = self.database(fetchall_values=[[METRIC], rows])
        with patch("momentum.routes.metrics.get_db", return_value=connection):
            response = self.client.post(
                "/metrics/estimate",
                data={
                    "metric_id": "11",
                    "target_quantity": "30",
                    "history_range": "latest10",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Best", response.data)
        self.assertIn(b"Average", response.data)
        self.assertIn(b"Worst", response.data)
        self.assertIn(b"2 samples", response.data)
        self.assertIn(b"Latest 10 records", response.data)
        self.assertIn(b"Historical productivity", response.data)
        self.assertIn(b"pages per hour, from oldest to newest", response.data)
        self.assertIn(
            b'<details class="metric-productivity-chart mt-3">', response.data
        )
        self.assertIn(b"metric-productivity-chart-toggle", response.data)
        self.assertIn(b"metric-chart-line", response.data)
        self.assertIn(b"metric-chart-area", response.data)
        self.assertIn(b'viewBox="0 0 900 292"', response.data)
        self.assertLess(
            response.data.index(b"Historical productivity"),
            response.data.index(b"Duration estimate"),
        )
        self.assertLess(
            response.data.index(b"Duration estimate"),
            response.data.index(b"Best"),
        )
        history_query, parameters = cursor.execute.call_args_list[-1].args
        self.assertIn("LIMIT 10", history_query)
        self.assertIn("md.user_id = %s", history_query)
        self.assertIn("te.user_id = %s", history_query)
        self.assertEqual(parameters, (11, 7, 7))

    def test_user_can_choose_all_available_history(self):
        rows = [("10", self.start, self.start + timedelta(hours=1))]
        connection, cursor = self.database(fetchall_values=[[METRIC], rows])
        with patch("momentum.routes.metrics.get_db", return_value=connection):
            response = self.client.post(
                "/metrics/estimate",
                data={
                    "metric_id": "11",
                    "target_quantity": "20",
                    "history_range": "all",
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"All available history", response.data)
        self.assertIn(b"Single-sample estimate", response.data)
        self.assertNotIn("LIMIT 10", cursor.execute.call_args_list[-1].args[0])

    def test_no_valid_history_has_clear_message(self):
        connection, _cursor = self.database(fetchall_values=[[METRIC], []])
        with patch("momentum.routes.metrics.get_db", return_value=connection):
            response = self.client.post(
                "/metrics/estimate",
                data={
                    "metric_id": "11",
                    "target_quantity": "20",
                    "history_range": "latest10",
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Not enough history for an estimate", response.data)
        self.assertIn(b"0 samples", response.data)
        self.assertNotIn(b"Historical productivity", response.data)

    def test_another_users_metric_is_hidden(self):
        connection, cursor = self.database(fetchall_values=[[METRIC]])
        with patch("momentum.routes.metrics.get_db", return_value=connection):
            response = self.client.post(
                "/metrics/estimate",
                data={
                    "metric_id": "99",
                    "target_quantity": "20",
                    "history_range": "latest10",
                },
            )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(cursor.fetchall.call_count, 1)

    def test_free_or_expired_user_is_forbidden(self):
        connection, cursor = self.database(tier="free")
        with patch("momentum.routes.metrics.get_db", return_value=connection):
            response = self.client.get("/metrics/estimate")
        self.assertEqual(response.status_code, 403)
        cursor.fetchall.assert_not_called()


if __name__ == "__main__":
    unittest.main()
