"""Acceptance tests for CMP2-11 Free export limits."""

import unittest
from datetime import date, datetime
from unittest.mock import MagicMock, patch

import psycopg2

from momentum import create_app
from momentum.db import validate_export_request


class FreeExportLimitTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "export.user"

    def test_exactly_31_calendar_days_is_a_valid_range(self):
        self.assertIsNone(validate_export_request("2026-08-01", "2026-08-31"))

    def test_invalid_date_range_has_a_clear_message(self):
        self.assertEqual(
            validate_export_request("2026-08-31", "2026-08-01"),
            "End date cannot be earlier than the start date.",
        )

    def test_database_free_limit_error_is_shown_to_the_user(self):
        with (
            patch("momentum.routes.reports.verify_user_projects", return_value=True),
            patch(
                "momentum.routes.reports.get_csv_export_data",
                side_effect=psycopg2.DatabaseError(),
            ),
            patch(
                "momentum.routes.reports.export_error_message",
                return_value="Free accounts may export one project and at most 31 days",
            ),
            patch("momentum.routes.reports.get_exportable_projects", return_value=[]),
        ):
            response = self.client.post(
                "/reports/export",
                data={
                    "start_date": "2026-08-01",
                    "end_date": "2026-09-01",
                    "project_ids": ["3", "4"],
                    "action": "preview",
                },
                follow_redirects=True,
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            b"Free accounts may export one project and at most 31 days",
            response.data,
        )

    def test_project_export_checks_current_subscription_before_rows(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (8, "Alpha", "owner", None)
        cursor.fetchall.return_value = []

        with (
            patch("momentum.routes.projects.get_db", return_value=connection),
            patch("momentum.routes.projects.assert_export_allowed") as allowed,
        ):
            response = self.client.post(
                "/projects/8/export",
                data={
                    "start_timestamp": "2026-08-01T09:00:00",
                    "end_timestamp": "2026-08-31T17:30:00",
                    "action": "preview",
                },
            )

        self.assertEqual(response.status_code, 200)
        allowed.assert_called_once_with(
            connection, 7, [8], date(2026, 8, 1), date(2026, 8, 31)
        )


if __name__ == "__main__":
    unittest.main()
