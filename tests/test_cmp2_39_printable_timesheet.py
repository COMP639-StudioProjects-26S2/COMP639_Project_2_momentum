"""Acceptance coverage for CMP2-39 printable timesheets."""

import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from momentum import create_app


LOCAL_TIME_ZONE = ZoneInfo("Pacific/Auckland")


class PrintableTimesheetTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "print.user"

    @staticmethod
    def connection(tier="premium", rows=None):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (tier,)
        cursor.fetchall.side_effect = [
            [(3, "Project Alpha"), (4, "Project Beta")],
            rows or [],
        ]
        return connection, cursor

    def test_trial_or_premium_user_can_select_projects_and_dates(self):
        connection, _cursor = self.connection(tier="trial")
        with patch("momentum.routes.timesheet_export.get_db", return_value=connection):
            response = self.client.get("/timesheet/printable")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'type="checkbox"', response.data)
        self.assertIn(b"Project Alpha", response.data)
        self.assertIn(b'name="start_date"', response.data)
        self.assertIn(b'name="end_date"', response.data)
        self.assertIn(b"Timesheet columns", response.data)

    def test_free_user_is_shown_the_plan_gate(self):
        connection, cursor = self.connection(tier="free")
        with patch("momentum.routes.timesheet_export.get_db", return_value=connection):
            response = self.client.get("/timesheet/printable")

        self.assertIn(b"require Trial or Premium", response.data)
        self.assertEqual(cursor.execute.call_count, 1)

    def test_preview_contains_selected_projects_entries_and_total(self):
        start = datetime(2026, 9, 2, 9, 0, tzinfo=LOCAL_TIME_ZONE)
        rows = [
            (3, "Project Alpha", start, start + timedelta(hours=2, minutes=45), "Design", "Client review"),
            (4, "Project Beta", start + timedelta(days=1), start + timedelta(days=1, hours=1), "Meeting", None),
        ]
        connection, cursor = self.connection(rows=rows)
        with patch("momentum.routes.timesheet_export.get_db", return_value=connection):
            response = self.client.post(
                "/timesheet/printable",
                data={
                    "project_ids": ["3", "4"],
                    "start_date": "2026-09-01",
                    "end_date": "2026-09-30",
                    "columns": ["date", "start", "end", "project_name", "activity", "description", "duration"],
                    "column_order": ["date", "start", "end", "project_name", "activity", "description", "duration"],
                    "action": "preview",
                },
            )

        self.assertEqual(response.status_code, 200)
        for value in (b"Timesheet preview", b"Project Alpha", b"Project Beta", b"Client review", b"3h 45m"):
            self.assertIn(value, response.data)
        entry_query, parameters = cursor.execute.call_args.args
        self.assertIn("te.user_id = %s", entry_query)
        self.assertIn("te.project_id = ANY(%s)", entry_query)
        self.assertEqual(parameters[0:2], (7, [3, 4]))

    def test_unavailable_project_is_rejected_before_entry_query(self):
        connection, cursor = self.connection()
        with patch("momentum.routes.timesheet_export.get_db", return_value=connection):
            response = self.client.post(
                "/timesheet/printable",
                data={
                    "project_ids": "999",
                    "start_date": "2026-09-01",
                    "end_date": "2026-09-30",
                    "columns": "date",
                    "column_order": "date",
                },
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"authorised to access", response.data)
        self.assertEqual(cursor.execute.call_count, 2)

    def test_html_and_pdf_use_the_same_fixed_report(self):
        start = datetime(2026, 9, 2, 9, 0, tzinfo=LOCAL_TIME_ZONE)
        row = (3, "Project Alpha", start, start + timedelta(hours=2), "Design", "Client review")
        form = {
            "project_ids": "3",
            "start_date": "2026-09-01",
            "end_date": "2026-09-30",
            "columns": ["date", "start", "end", "project_name", "activity", "description", "duration"],
            "column_order": ["date", "start", "end", "project_name", "activity", "description", "duration"],
        }

        html_connection, _ = self.connection(rows=[row])
        with patch("momentum.routes.timesheet_export.get_db", return_value=html_connection):
            html_response = self.client.post(
                "/timesheet/printable", data=form | {"action": "html"}
            )
        self.assertIn(b"Print timesheet", html_response.data)
        self.assertIn(b"Project Alpha", html_response.data)
        self.assertIn(b"2h 00m", html_response.data)

        pdf_connection, _ = self.connection(rows=[row])
        with patch("momentum.routes.timesheet_export.get_db", return_value=pdf_connection):
            pdf_response = self.client.post(
                "/timesheet/printable", data=form | {"action": "pdf"}
            )
        self.assertEqual(pdf_response.mimetype, "application/pdf")
        self.assertTrue(pdf_response.data.startswith(b"%PDF-1.4"))
        self.assertTrue(pdf_response.data.rstrip().endswith(b"%%EOF"))
        self.assertIn(b"Project Alpha", pdf_response.data)
        self.assertIn(b"2h 00m", pdf_response.data)
        self.assertIn("attachment", pdf_response.headers["Content-Disposition"])


if __name__ == "__main__":
    unittest.main()
