"""Acceptance tests for CMP2-44 Metric values on Time Entries."""

import unittest
from datetime import datetime
from decimal import Decimal
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import psycopg2
from flask import render_template
from werkzeug.datastructures import MultiDict

from momentum import create_app
from momentum.metric_values import prepare_metric_inputs


ACTIVE_METRICS = [
    {
        "metric_id": 4,
        "name": "Pages written",
        "unit": "pages",
        "description": "Completed report pages",
        "archived": False,
        "saved_value": "",
    },
    {
        "metric_id": 8,
        "name": "Cases resolved",
        "unit": "cases",
        "description": "Resolved support cases",
        "archived": False,
        "saved_value": "",
    },
]


class MetricValueValidationTests(unittest.TestCase):
    def test_multiple_positive_values_are_accepted(self):
        inputs, values, errors = prepare_metric_inputs(
            ACTIVE_METRICS,
            MultiDict(
                [
                    ("metric_ids", "4"),
                    ("metric_ids", "8"),
                    ("metric_value_4", "12.5"),
                    ("metric_value_8", "3"),
                ]
            ),
        )
        self.assertEqual(errors, [])
        self.assertEqual(
            values,
            [
                {"metric_id": 4, "value": Decimal("12.5")},
                {"metric_id": 8, "value": Decimal("3")},
            ],
        )
        self.assertTrue(all(item["selected"] for item in inputs))

    def test_blank_zero_negative_and_invalid_values_are_rejected(self):
        for value, message in (
            ("", "Enter a value"),
            ("0", "greater than zero"),
            ("-2", "greater than zero"),
            ("not-a-number", "valid positive number"),
        ):
            with self.subTest(value=value):
                _inputs, values, errors = prepare_metric_inputs(
                    ACTIVE_METRICS,
                    MultiDict(
                        [("metric_ids", "4"), ("metric_value_4", value)]
                    ),
                )
                self.assertEqual(values, [])
                self.assertTrue(any(message in error for error in errors))

    def test_duplicate_or_unowned_metric_is_rejected(self):
        _inputs, _values, duplicate_errors = prepare_metric_inputs(
            ACTIVE_METRICS,
            MultiDict(
                [
                    ("metric_ids", "4"),
                    ("metric_ids", "4"),
                    ("metric_value_4", "2"),
                ]
            ),
        )
        self.assertIn(
            "Each Metric can be added only once to a Time Entry.",
            duplicate_errors,
        )

        _inputs, _values, ownership_errors = prepare_metric_inputs(
            ACTIVE_METRICS,
            MultiDict(
                [("metric_ids", "99"), ("metric_value_99", "2")]
            ),
        )
        self.assertIn("Select only one of your active Metrics.", ownership_errors)


class TimeEntryMetricRouteTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 7
            browser_session["username"] = "metric.owner"
            browser_session["subscription_status"] = "premium"
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.form = {
            "entry_date": "2026-10-06",
            "end_date": "2026-10-06",
            "start_time": "09:00",
            "end_time": "10:00",
            "activity": "Draft report",
            "description": "Sprint report",
            "metric_ids": "4",
            "metric_value_4": "6.5",
        }

    def test_create_saves_time_entry_and_metric_in_one_commit(self):
        self.cursor.fetchone.return_value = (81,)
        with patch(
            "momentum.routes.time_entries.get_db", return_value=self.connection
        ), patch(
            "momentum.routes.time_entries.accessible_project",
            return_value=(22, "Project", "owner"),
        ), patch(
            "momentum.routes.time_entries.current_metric_form_state",
            return_value=(True, ACTIVE_METRICS),
        ), patch(
            "momentum.routes.time_entries.has_overlapping_time_entry",
            return_value=False,
        ), patch(
            "momentum.routes.time_entries.award_achievements", return_value=[]
        ):
            response = self.client.post(
                "/projects/22/time-entries/new", data=self.form
            )

        self.assertEqual(response.status_code, 302)
        queries = [call.args[0] for call in self.cursor.execute.call_args_list]
        self.assertTrue(any("INSERT INTO time_entries" in query for query in queries))
        metric_call = next(
            call
            for call in self.cursor.execute.call_args_list
            if "INSERT INTO time_entry_metric_values" in call.args[0]
        )
        self.assertEqual(metric_call.args[1], (81, 4, Decimal("6.5")))
        self.connection.commit.assert_called_once()

    def test_metric_failure_rolls_back_the_time_entry(self):
        self.cursor.fetchone.return_value = (81,)

        def execute(query, values=None):
            if "INSERT INTO time_entry_metric_values" in query:
                raise psycopg2.IntegrityError("invalid metric")

        self.cursor.execute.side_effect = execute
        with patch(
            "momentum.routes.time_entries.get_db", return_value=self.connection
        ), patch(
            "momentum.routes.time_entries.accessible_project",
            return_value=(22, "Project", "owner"),
        ), patch(
            "momentum.routes.time_entries.current_metric_form_state",
            return_value=(True, ACTIVE_METRICS),
        ), patch(
            "momentum.routes.time_entries.has_overlapping_time_entry",
            return_value=False,
        ):
            response = self.client.post(
                "/projects/22/time-entries/new", data=self.form
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"could not be saved", response.data)
        self.connection.rollback.assert_called_once()
        self.connection.commit.assert_not_called()

    def test_owner_can_remove_a_saved_metric_during_edit(self):
        nz = ZoneInfo("Pacific/Auckland")
        entry = (
            81,
            22,
            "Project",
            datetime(2026, 10, 6, 9, 0, tzinfo=nz),
            datetime(2026, 10, 6, 10, 0, tzinfo=nz),
            "Draft report",
            "Sprint report",
        )
        saved = [dict(ACTIVE_METRICS[0], saved_value="6.5")]
        edit_form = dict(self.form)
        edit_form.pop("metric_ids")
        edit_form.pop("metric_value_4")

        with patch(
            "momentum.routes.time_entries.get_db", return_value=self.connection
        ), patch(
            "momentum.routes.time_entries.editable_entry", return_value=entry
        ), patch(
            "momentum.routes.time_entries.current_metric_form_state",
            return_value=(True, saved),
        ), patch(
            "momentum.routes.time_entries.has_overlapping_time_entry",
            return_value=False,
        ), patch(
            "momentum.routes.time_entries.award_achievements", return_value=[]
        ):
            response = self.client.post("/time-entries/81/edit", data=edit_form)

        self.assertEqual(response.status_code, 302)
        delete_call = next(
            call
            for call in self.cursor.execute.call_args_list
            if "DELETE FROM time_entry_metric_values" in call.args[0]
        )
        self.assertEqual(delete_call.args[1], (81, 4))
        self.connection.commit.assert_called_once()

    def test_other_users_entry_is_not_available_for_metric_changes(self):
        with patch(
            "momentum.routes.time_entries.get_db", return_value=self.connection
        ), patch(
            "momentum.routes.time_entries.editable_entry", return_value=None
        ):
            response = self.client.post("/time-entries/91/edit", data=self.form)
        self.assertEqual(response.status_code, 404)
        self.connection.commit.assert_not_called()

    def test_saved_values_render_with_the_time_entry(self):
        with self.app.test_request_context("/"):
            html = render_template(
                "time_entries/_metric_values.html",
                metric_values=[
                    {
                        "name": "Pages written",
                        "unit": "pages",
                        "value": "6.5",
                    }
                ],
            )
        self.assertIn("6.5", html)
        self.assertIn("pages", html)
        self.assertIn("Pages written", html)


if __name__ == "__main__":
    unittest.main()
