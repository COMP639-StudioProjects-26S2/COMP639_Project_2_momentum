"""Acceptance tests for CMP2-56 optional AI Metric explanations."""

import json
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from momentum import create_app
from momentum.ai_insights import AIInsightUnavailable, generate_metric_insight
from momentum.services.metric_analysis import build_anonymised_insight_summary

METRIC = (11, "Pages written", "pages", "Report output", None, True)


class OpenRouterClientTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "OPENROUTER_API_KEY": "test-key",
                "OPENROUTER_API_URL": "https://example.test/chat",
                "OPENROUTER_MODEL": "google/gemini-3.1-flash-lite",
                "OPENROUTER_TIMEOUT": 4,
            }
        )

    def test_client_uses_low_variance_prompt_and_returns_plain_content(self):
        response = MagicMock()
        response.read.return_value = json.dumps(
            {"choices": [{"message": {"content": " Plan around the average. "}}]}
        ).encode()
        response_context = MagicMock()
        response_context.__enter__.return_value = response

        with (
            self.app.app_context(),
            patch(
                "momentum.ai_insights.urlopen", return_value=response_context
            ) as open_url,
        ):
            insight = generate_metric_insight(
                "estimate",
                {
                    "sample_count": 3,
                    "email": "private@example.com",
                    "task_description": "Confidential client work",
                    "official_estimates": [
                        {"case": "Average", "customer_email": "private@example.com"}
                    ],
                },
            )

        self.assertEqual(insight, "Plan around the average.")
        request = open_url.call_args.args[0]
        payload = json.loads(request.data.decode())
        self.assertEqual(payload["model"], "google/gemini-3.1-flash-lite")
        self.assertEqual(payload["reasoning_effort"], "minimal")
        self.assertEqual(payload["temperature"], 0.2)
        self.assertIn("Do not", payload["messages"][0]["content"])
        provider_message = payload["messages"][1]["content"].lower()
        self.assertNotIn("email", provider_message)
        self.assertNotIn("confidential", provider_message)
        self.assertNotIn("private@example.com", provider_message)

    def test_missing_key_is_a_non_provider_error(self):
        self.app.config["OPENROUTER_API_KEY"] = ""
        with self.app.app_context(), self.assertRaises(AIInsightUnavailable):
            generate_metric_insight("estimate", {"sample_count": 2})


class MetricInsightRouteTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 7
            browser_session["username"] = "metric.owner"
            browser_session["subscription_status"] = "premium"
        self.start = datetime(2026, 10, 1, 9, 0, tzinfo=ZoneInfo("Pacific/Auckland"))
        self.history_rows = [
            ("10", self.start, self.start + timedelta(hours=1)),
            (
                "10",
                self.start - timedelta(days=1),
                self.start - timedelta(days=1) + timedelta(hours=2),
            ),
        ]

    @staticmethod
    def estimate_database(rows):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = ("premium",)
        cursor.fetchall.side_effect = [[METRIC], rows]
        return connection

    def test_estimator_calls_ai_with_anonymous_server_calculated_summary(self):
        connection = self.estimate_database(self.history_rows)
        with (
            patch("momentum.routes.metrics.get_db", return_value=connection),
            patch(
                "momentum.routes.metrics.generate_metric_insight",
                return_value="Recent output is improving. Plan around the average.",
            ) as generate,
        ):
            response = self.client.post(
                "/metrics/estimate",
                data={
                    "metric_id": "11",
                    "target_quantity": "30",
                    "history_range": "latest10",
                    "action": "ai_insight",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Recent output is improving", response.data)
        context_type, summary = generate.call_args.args
        self.assertEqual(context_type, "estimate")
        self.assertEqual(summary["sample_count"], 2)
        self.assertEqual(
            [item["case"] for item in summary["official_estimates"]],
            ["Best", "Average", "Worst"],
        )
        self.assertNotIn("user_id", summary)
        self.assertNotIn("email", summary)
        self.assertNotIn("task_description", summary)
        self.assertNotIn("metric", summary)
        self.assertNotIn("unit", summary)

    def test_insufficient_history_does_not_call_ai(self):
        connection = self.estimate_database(self.history_rows[:1])
        with (
            patch("momentum.routes.metrics.get_db", return_value=connection),
            patch("momentum.routes.metrics.generate_metric_insight") as generate,
        ):
            response = self.client.post(
                "/metrics/estimate",
                data={
                    "metric_id": "11",
                    "target_quantity": "30",
                    "history_range": "latest10",
                    "action": "ai_insight",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"at least two valid results", response.data)
        self.assertIn(b"Single-sample estimate", response.data)
        generate.assert_not_called()

    def test_provider_failure_keeps_official_estimates_visible(self):
        connection = self.estimate_database(self.history_rows)
        with (
            patch("momentum.routes.metrics.get_db", return_value=connection),
            patch(
                "momentum.routes.metrics.generate_metric_insight",
                side_effect=AIInsightUnavailable("AI is temporarily unavailable."),
            ),
        ):
            response = self.client.post(
                "/metrics/estimate",
                data={
                    "metric_id": "11",
                    "target_quantity": "30",
                    "history_range": "latest10",
                    "action": "ai_insight",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"AI is temporarily unavailable", response.data)
        self.assertIn(b"Best", response.data)
        self.assertIn(b"Average", response.data)
        self.assertIn(b"Worst", response.data)

    def test_task_entry_uses_target_owner_history_without_task_text(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [
            ("premium",),
            (
                "Write private report",
                date(2026, 10, 20),
                11,
                Decimal("30"),
                7,
                "latest_10",
                "Pages written",
                "pages",
                7,
            ),
        ]
        cursor.fetchall.return_value = self.history_rows
        project = {"project_id": 3, "name": "Research", "current_user_role": "owner"}

        with (
            patch("momentum.routes.metrics.get_db", return_value=connection),
            patch("momentum.routes.metrics.accessible_project", return_value=project),
            patch(
                "momentum.routes.metrics.generate_metric_insight",
                return_value="Use two focused sessions and keep a buffer.",
            ) as generate,
        ):
            response = self.client.post("/metrics/projects/3/tasks/8/insight")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Use two focused sessions", response.data)
        context_type, summary = generate.call_args.args
        self.assertEqual(context_type, "task")
        self.assertEqual(summary["task_due_date"], "2026-10-20")
        self.assertNotIn("Write private report", json.dumps(summary))

    def test_task_target_using_another_users_history_is_forbidden(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [
            ("premium",),
            ("Task", None, 11, Decimal("30"), 99, "latest_10", "Pages", "pages", 99),
        ]
        project = {"project_id": 3, "name": "Research", "current_user_role": "owner"}
        with (
            patch("momentum.routes.metrics.get_db", return_value=connection),
            patch("momentum.routes.metrics.accessible_project", return_value=project),
            patch("momentum.routes.metrics.generate_metric_insight") as generate,
        ):
            response = self.client.post("/metrics/projects/3/tasks/8/insight")
        self.assertEqual(response.status_code, 403)
        generate.assert_not_called()


class AnonymousSummaryTests(unittest.TestCase):
    def test_summary_contains_statistics_but_no_identity_or_task_text(self):
        started = datetime(2026, 10, 1, 9, 0)
        rows = [("10", started, started + timedelta(hours=2))]
        result = {
            "target_quantity": "20",
            "range_label": "Latest 10 records",
            "sample_count": 1,
            "estimates": [
                {"label": "Estimate", "hours_text": "4.00", "duration_text": "4 hr"}
            ],
        }
        summary = build_anonymised_insight_summary(result, rows)
        self.assertEqual(
            summary["historical_rates_per_hour_oldest_to_newest"], ["5.00"]
        )
        self.assertEqual(
            set(summary),
            {
                "target_quantity",
                "history_scope",
                "sample_count",
                "historical_rates_per_hour_oldest_to_newest",
                "official_estimates",
            },
        )


if __name__ == "__main__":
    unittest.main()
