import csv
import io
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from momentum import create_app


LOCAL_TIME_ZONE = ZoneInfo("Pacific/Auckland")

EXPECTED_HEADERS = [
    "Start Timestamp",
    "End Timestamp",
    "Project Name",
    "Activity",
    "Description",
    "Duration",
]


class TimesheetExportTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-secret",
            }
        )
        self.client = self.app.test_client()

    def log_in(self, user_id=7):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "export.user"

    def test_anonymous_user_must_log_in(self):
        response = self.client.get("/timesheet/export")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"],
            "/login?next=/timesheet/export",
        )

    def test_export_page_displays_timestamp_fields(self):
        self.log_in()

        response = self.client.get("/timesheet/export")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'name="start_timestamp"', response.data)
        self.assertIn(b'name="end_timestamp"', response.data)
        self.assertIn(b"Preview entries", response.data)
        self.assertIn(b"Download CSV", response.data)
        self.assertIn(b'href="/reports/visual"', response.data)
        self.assertIn(b"Daily time by project", response.data)

    def test_preview_displays_the_same_formatted_entry_values(self):
        self.log_in(user_id=7)
        entry_start = datetime(
            2026, 8, 20, 9, 0, tzinfo=LOCAL_TIME_ZONE
        )
        entry_end = entry_start + timedelta(hours=2, minutes=45)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [
            (
                entry_start,
                entry_end,
                "Project Alpha",
                "Client work",
                "Prepared the report.",
            )
        ]

        with patch(
            "momentum.routes.timesheet_export.get_db",
            return_value=connection,
        ):
            response = self.client.post(
                "/timesheet/export",
                data={
                    "start_timestamp": "2026-08-20T08:00",
                    "end_timestamp": "2026-08-20T18:00",
                    "action": "preview",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Content-Disposition", response.headers)
        self.assertIn(b"Matching time entries", response.data)
        self.assertIn(b"2026-08-20 09:00:00", response.data)
        self.assertIn(b"2026-08-20 11:45:00", response.data)
        self.assertIn(b"Project Alpha", response.data)
        self.assertIn(b"Client work", response.data)
        self.assertIn(b"Prepared the report.", response.data)
        self.assertIn(b"2.75", response.data)

    def test_empty_preview_displays_a_clear_message(self):
        self.log_in()
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []

        with patch(
            "momentum.routes.timesheet_export.get_db",
            return_value=connection,
        ):
            response = self.client.post(
                "/timesheet/export",
                data={
                    "start_timestamp": "2026-08-20T08:00",
                    "end_timestamp": "2026-08-20T18:00",
                    "action": "preview",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"No time entries match", response.data)

    def test_end_before_start_is_rejected(self):
        self.log_in()

        response = self.client.post(
            "/timesheet/export",
            data={
                "start_timestamp": "2026-08-20T12:00",
                "end_timestamp": "2026-08-20T10:00",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn(
            b"End timestamp cannot be earlier",
            response.data,
        )
        self.assertNotIn(
            "attachment",
            response.headers.get("Content-Disposition", ""),
        )

    def test_csv_contains_only_matching_user_entries(self):
        self.log_in(user_id=7)

        entry_start = datetime(
            2026, 8, 20, 9, 0, tzinfo=LOCAL_TIME_ZONE
        )
        entry_end = entry_start + timedelta(
            hours=2,
            minutes=45,
        )

        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [
            (
                entry_start,
                entry_end,
                "Project, Alpha",
                "Client work",
                'Client said "yes".',
            )
        ]

        with patch(
            "momentum.routes.timesheet_export.get_db",
            return_value=connection,
        ):
            response = self.client.post(
                "/timesheet/export",
                data={
                    "start_timestamp": "2026-08-20T08:00",
                    "end_timestamp": "2026-08-20T18:00",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "text/csv")
        self.assertIn(
            "attachment",
            response.headers["Content-Disposition"],
        )

        csv_rows = list(
            csv.reader(
                io.StringIO(response.data.decode("utf-8"))
            )
        )

        self.assertEqual(csv_rows[0], EXPECTED_HEADERS)
        self.assertEqual(
            csv_rows[1],
            [
                "2026-08-20 09:00:00",
                "2026-08-20 11:45:00",
                "Project, Alpha",
                "Client work",
                'Client said "yes".',
                "2.75",
            ],
        )

        query, parameters = cursor.execute.call_args.args

        self.assertIn("te.user_id = %s", query)
        self.assertIn(
            "pm.role IN ('owner', 'collaborator')",
            query,
        )
        self.assertIn("te.start_timestamp >= %s", query)
        self.assertIn("te.end_timestamp <= %s", query)
        self.assertEqual(parameters[0], 7)
        self.assertEqual(parameters[1], 7)

    def test_no_matching_entries_returns_header_only(self):
        self.log_in()

        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []

        with patch(
            "momentum.routes.timesheet_export.get_db",
            return_value=connection,
        ):
            response = self.client.post(
                "/timesheet/export",
                data={
                    "start_timestamp": "2026-08-20T08:00",
                    "end_timestamp": "2026-08-20T18:00",
                },
            )

        csv_rows = list(
            csv.reader(
                io.StringIO(response.data.decode("utf-8"))
            )
        )

        self.assertEqual(csv_rows, [EXPECTED_HEADERS])


if __name__ == "__main__":
    unittest.main()
