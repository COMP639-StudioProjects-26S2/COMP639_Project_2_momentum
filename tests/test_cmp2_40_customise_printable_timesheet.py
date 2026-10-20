"""Acceptance coverage for CMP2-40 printable-timesheet customisation."""

import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from momentum import create_app
from momentum.services.timesheets import _date_text, _duration_text, _time_text

LOCAL_TIME_ZONE = ZoneInfo("Pacific/Auckland")


class CustomPrintableTimesheetTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "print.user"

    @staticmethod
    def connection(rows=None):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = ("premium",)
        cursor.fetchall.side_effect = [[(3, "Project Alpha")], rows or []]
        return connection

    @staticmethod
    def form(action="preview"):
        return {
            "project_ids": "3",
            "start_date": "2026-09-01",
            "end_date": "2026-09-30",
            "columns": ["duration", "date", "activity"],
            "column_order": [
                "duration",
                "date",
                "activity",
                "start",
                "end",
                "project_name",
                "description",
            ],
            "date_format": "ymd",
            "time_format": "12",
            "duration_format": "decimal",
            "action": action,
        }

    def test_form_offers_columns_order_controls_and_formats(self):
        with patch(
            "momentum.routes.timesheet_export.get_db", return_value=self.connection()
        ):
            response = self.client.get("/timesheet/printable")

        self.assertEqual(response.status_code, 200)
        for value in (
            b"Timesheet columns",
            b"Move Date up",
            b"DD/MM/YYYY",
            b"12-hour",
            b"Clock format",
        ):
            self.assertIn(value, response.data)

    def test_at_least_one_column_must_remain_selected(self):
        form = self.form()
        form.pop("columns")
        with patch(
            "momentum.routes.timesheet_export.get_db", return_value=self.connection()
        ):
            response = self.client.post("/timesheet/printable", data=form)

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Select at least one column", response.data)

    def test_preview_uses_selected_order_and_display_formats(self):
        start = datetime(2026, 9, 2, 14, 5, tzinfo=LOCAL_TIME_ZONE)
        row = (
            3,
            "Project Alpha",
            start,
            start + timedelta(hours=2, minutes=45),
            "Design",
            "Private detail",
        )
        with patch(
            "momentum.routes.timesheet_export.get_db",
            return_value=self.connection([row]),
        ):
            response = self.client.post("/timesheet/printable", data=self.form())

        self.assertEqual(response.status_code, 200)
        page = response.data.decode()
        report = page[page.index("printable-timesheet-header") :]
        self.assertLess(report.index(">Duration<"), report.index(">Date<"))
        self.assertLess(report.index(">Date<"), report.index(">Activity<"))
        self.assertNotIn(">Description<", report)
        self.assertIn("2026-09-02", report)
        self.assertIn("2.75", report)
        self.assertNotIn("Private detail", report)

    def test_html_and_pdf_share_the_custom_order_and_values(self):
        start = datetime(2026, 9, 2, 14, 5, tzinfo=LOCAL_TIME_ZONE)
        row = (
            3,
            "Project Alpha",
            start,
            start + timedelta(hours=2, minutes=45),
            "Design",
            None,
        )
        with patch(
            "momentum.routes.timesheet_export.get_db",
            return_value=self.connection([row]),
        ):
            html = self.client.post("/timesheet/printable", data=self.form("html"))
        with patch(
            "momentum.routes.timesheet_export.get_db",
            return_value=self.connection([row]),
        ):
            pdf = self.client.post("/timesheet/printable", data=self.form("pdf"))

        self.assertIn(b"Duration", html.data)
        self.assertIn(b"2026-09-02", html.data)
        self.assertIn(b"2.75", html.data)
        self.assertIn(b"Duration | Date | Activity", pdf.data)
        self.assertIn(b"2.75 | 2026-09-02 | Design", pdf.data)

    def test_duration_formats_do_not_change_the_seconds(self):
        seconds = 2 * 3600 + 45 * 60
        self.assertEqual(_duration_text(seconds, "decimal"), "2.75")
        self.assertEqual(_duration_text(seconds, "hours_minutes"), "2h 45m")
        self.assertEqual(_duration_text(seconds, "clock"), "2:45:00")
        self.assertEqual(seconds, 9900)

    def test_date_and_time_formats_match_the_selected_display(self):
        value = datetime(2026, 9, 2, 14, 5)
        self.assertEqual(_date_text(value, "dmy"), "02/09/2026")
        self.assertEqual(_date_text(value, "ymd"), "2026-09-02")
        self.assertEqual(_time_text(value, "24"), "14:05")
        self.assertEqual(_time_text(value, "12"), "2:05 PM")


if __name__ == "__main__":
    unittest.main()
