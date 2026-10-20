"""CMP2-47 behavioural tests; database operations mocked where noted."""

import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

from flask import render_template

from momentum import create_app
from momentum.metrics import (
    calculate_estimates,
    estimate,
    own_metric,
    positive_value,
    save_actual,
    save_task_target,
)
from tests import test_cmp2_27_task_work_session as task_fixture

ENDED_AT = task_fixture.ENDED_AT


class MetricCalculations(unittest.TestCase):
    def test_invalid_values(self):
        for value in (
            "",
            "0",
            "-1",
            "abc",
            "NaN",
            "Infinity",
            "0.00001",
            "100000000000000",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                positive_value(value)

    def test_exact_statistics_not_average_durations(self):
        e = calculate_estimates([10, 30], 60)
        self.assertEqual(
            (e["best"], e["average"], e["worst"]), (Decimal(2), Decimal(3), Decimal(6))
        )

    def test_empty_history(self):
        self.assertIn("Insufficient", calculate_estimates([], 10)["message"])

    def test_one_sample(self):
        e = calculate_estimates([5], 10)
        self.assertEqual(e["best"], e["worst"])
        self.assertIn("Single-sample", e["message"])

    def test_latest_ten_and_user_isolation(self):
        c = MagicMock()
        c.fetchall.return_value = [(Decimal(10),)]
        estimate(c, 4, 9, 20)
        sql, params = c.execute.call_args.args
        self.assertEqual(params, (9, 4, 4))
        self.assertIn("LIMIT 10", sql)
        self.assertIn("NOT EXISTS", sql)

    def test_all_history(self):
        c = MagicMock()
        c.fetchall.return_value = []
        estimate(c, 4, 9, 20, "all")
        self.assertNotIn("LIMIT 10", c.execute.call_args.args[0])

    def test_invalid_history(self):
        with self.assertRaises(ValueError):
            estimate(MagicMock(), 4, 9, 20, "injected")


class MetricPersistence(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})

    def test_target_does_not_write_actuals(self):
        with self.app.test_request_context("/"):
            from flask import session

            session["user_id"] = 4
            c = MagicMock()
            c.fetchone.side_effect = [("premium",), ("Translation", "words")]
            save_task_target(
                c,
                7,
                dict(
                    metric_action="set",
                    metric_id="9",
                    metric_target="100",
                    history_mode="all",
                ),
            )
            sql, values = c.execute.call_args.args
            self.assertIn("todo_task_metric_targets", sql)
            self.assertEqual(values, (7, 9, Decimal(100), 4, "all"))
            self.assertFalse(
                any(
                    "INSERT INTO time_entry_metric_values" in x.args[0]
                    for x in c.execute.call_args_list
                )
            )

    def test_no_metric_keeps_existing(self):
        c = MagicMock()
        save_task_target(c, 7, {})
        c.execute.assert_not_called()

    def test_optional_actual_skips_every_query(self):
        c = MagicMock()
        save_actual(c, 901, {})
        c.execute.assert_not_called()

    def test_actual_uses_actor_not_estimate_owner(self):
        with self.app.test_request_context("/"):
            from flask import session

            session["user_id"] = 8
            c = MagicMock()
            c.fetchone.side_effect = [("trial",), ("Output", "items")]
            save_actual(c, 901, dict(actual_metric_id="3", actual_metric_value="12"))
            self.assertIn((3, 8), [x.args[1] for x in c.execute.call_args_list])
            self.assertEqual(c.execute.call_args.args[1], (901, 3, Decimal(12)))

    def test_other_users_metric_rejected(self):
        c = MagicMock()
        c.fetchone.return_value = None
        with self.assertRaises(ValueError):
            own_metric(c, 4, 99)

    def test_free_cannot_set_target(self):
        from werkzeug.exceptions import Forbidden

        with self.app.test_request_context("/"):
            from flask import session

            session["user_id"] = 4
            c = MagicMock()
            c.fetchone.return_value = ("free",)
            with self.assertRaises(Forbidden):
                save_task_target(c, 7, dict(metric_action="set"))

    def test_completion_validation_failure_rolls_back(self):
        fixture = task_fixture.TaskWorkSessionTests()
        fixture.setUp()
        project = fixture.log_in()
        connection, cursor = fixture.connection()
        with (
            patch("momentum.routes.task_work_sessions.get_db", return_value=connection),
            patch(
                "momentum.routes.task_work_sessions._project_for_task",
                return_value=project,
            ),
            patch(
                "momentum.routes.task_work_sessions._task_for_update",
                return_value=fixture.task(status="in_progress"),
            ),
            patch(
                "momentum.routes.task_work_sessions._close_current_session",
                return_value=({"time_entry_id": 901, "ended_at": ENDED_AT}, None),
            ),
            patch(
                "momentum.routes.task_work_sessions.save_actual",
                side_effect=ValueError("Enter a positive number."),
            ),
        ):
            response = fixture.client.post(
                f"/projects/{fixture.project_id}/tasks/{fixture.task_id}/complete",
                data={"actual_metric_value": "-1"},
            )
        self.assertEqual(response.status_code, 302)
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()
        self.assertFalse(
            any(
                "status = 'completed'" in x.args[0]
                for x in cursor.execute.call_args_list
            )
        )

    def test_completion_attaches_actual_value_to_generated_entry_atomically(self):
        fixture = task_fixture.TaskWorkSessionTests()
        fixture.setUp()
        project = fixture.log_in()
        connection, cursor = fixture.connection()
        with (
            patch("momentum.routes.task_work_sessions.get_db", return_value=connection),
            patch(
                "momentum.routes.task_work_sessions._project_for_task",
                return_value=project,
            ),
            patch(
                "momentum.routes.task_work_sessions._task_for_update",
                return_value=fixture.task(status="in_progress"),
            ),
            patch(
                "momentum.routes.task_work_sessions._close_current_session",
                return_value=({"time_entry_id": 901, "ended_at": ENDED_AT}, None),
            ),
            patch("momentum.routes.task_work_sessions.save_actual") as save_actual,
            patch(
                "momentum.routes.task_work_sessions.award_achievements", return_value=[]
            ),
        ):
            response = fixture.client.post(
                f"/projects/{fixture.project_id}/tasks/{fixture.task_id}/complete",
                data={"actual_metric_id": "3", "actual_metric_value": "12"},
            )

        self.assertEqual(response.status_code, 302)
        save_actual.assert_called_once()
        self.assertEqual(save_actual.call_args.args[1], 901)
        self.assertEqual(save_actual.call_args.args[2]["actual_metric_value"], "12")
        self.assertTrue(
            any(
                "status = 'completed'" in call.args[0]
                for call in cursor.execute.call_args_list
            )
        )
        connection.commit.assert_called_once()

    def test_target_creation_failure_rolls_back_task(self):
        connection = MagicMock()
        c = connection.cursor.return_value.__enter__.return_value
        c.fetchone.return_value = (55,)
        client = self.app.test_client()
        with client.session_transaction() as s:
            s["user_id"] = 4
            s["subscription_status"] = "premium"
        with (
            patch("momentum.routes.project_tasks.get_db", return_value=connection),
            patch(
                "momentum.routes.project_tasks._project_for_task",
                return_value={
                    "project_id": 7,
                    "name": "P",
                    "current_user_role": "owner",
                    "is_archived": False,
                },
            ),
            patch(
                "momentum.routes.project_tasks.has_premium_access", return_value=True
            ),
            patch(
                "momentum.routes.project_tasks.save_task_target",
                side_effect=ValueError("Invalid target"),
            ),
            patch(
                "momentum.routes.project_tasks.render_template",
                return_value="Invalid target",
            ),
        ):
            response = client.post(
                "/projects/7/tasks/new",
                data={
                    "title": "Task",
                    "description": "Work",
                    "metric_action": "set",
                    "metric_target": "0",
                },
            )
        self.assertEqual(response.status_code, 400)
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()


class MetricTaskIntegrationUI(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})

    def test_story_47_does_not_replace_the_existing_my_metrics_page(self):
        endpoints = {
            rule.endpoint
            for rule in self.app.url_map.iter_rules()
            if str(rule) in {"/metrics", "/metrics/"}
        }
        self.assertEqual(endpoints, {"metrics.index"})

    def test_create_task_offers_only_no_target_or_add_target(self):
        with self.app.test_request_context("/"):
            html = render_template(
                "projects/_metric_fields.html",
                form={},
                metric_edit_allowed=lambda: True,
                metric_choices=lambda: [
                    {"metric_id": 3, "name": "Pages written", "unit": "pages"}
                ],
                task_metric_target=lambda _task_id: None,
            )
        self.assertIn("No Metric target", html)
        self.assertIn("Add a Metric target", html)
        self.assertIn("A Metric is a measurable unit", html)
        self.assertNotIn("data-metric-target-panel open", html)
        self.assertNotIn("Remove target", html)

    def test_edit_task_with_target_offers_keep_change_and_remove(self):
        target = {
            "metric_id": 3,
            "target_value": Decimal("20"),
            "history_mode": "latest_10",
            "name": "Pages written",
            "unit": "pages",
            "username": "andy",
        }
        with self.app.test_request_context("/"):
            html = render_template(
                "projects/_metric_fields.html",
                form={},
                task={"task_id": 7},
                metric_edit_allowed=lambda: True,
                metric_choices=lambda: [
                    {"metric_id": 3, "name": "Pages written", "unit": "pages"}
                ],
                task_metric_target=lambda _task_id: target,
            )
        self.assertIn("Keep current target", html)
        self.assertIn("Change target", html)
        self.assertIn("Remove target", html)
        self.assertIn("data-metric-target-panel open", html)
        self.assertIn("Estimate based on andy's personal history", html)


if __name__ == "__main__":
    unittest.main()
