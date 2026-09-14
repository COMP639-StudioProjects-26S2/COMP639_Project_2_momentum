import csv
import io
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from momentum import create_app


NZ = ZoneInfo("Pacific/Auckland")


class ExportSharedProjectEntriesTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()

    def log_in(self, user_id=1, username="member"):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = username

    @staticmethod
    def connection():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def test_owner_collaborator_and_viewer_can_open_export_form(self):
        for role in ("owner", "collaborator", "viewer"):
            with self.subTest(role=role):
                self.log_in()
                connection, cursor = self.connection()
                cursor.fetchone.return_value = (8, "Alpha", role, "Shared work")

                with patch("momentum.routes.projects.get_db", return_value=connection):
                    response = self.client.get("/projects/8/export")

                self.assertEqual(response.status_code, 200)
                self.assertIn(b"Start timestamp", response.data)
                self.assertIn(b"End timestamp", response.data)
                self.assertIn(b"Download CSV", response.data)

    def test_export_query_uses_inclusive_start_and_end_boundaries(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Alpha", "viewer", None)
        cursor.fetchall.return_value = []

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/export",
                data={
                    "start_timestamp": "2026-08-01T09:00:00",
                    "end_timestamp": "2026-08-31T17:30:00",
                },
            )

        self.assertEqual(response.status_code, 200)
        query, parameters = cursor.execute.call_args_list[-1].args
        self.assertIn("te.start_timestamp >= %s", query)
        self.assertIn("te.end_timestamp <= %s", query)
        self.assertEqual(parameters[0], 8)
        self.assertEqual(parameters[1], datetime(2026, 8, 1, 9, 0, tzinfo=NZ))
        self.assertEqual(parameters[2], datetime(2026, 8, 31, 17, 30, tzinfo=NZ))

    def test_end_before_start_does_not_generate_a_file(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Alpha", "owner", None)

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/export",
                data={
                    "start_timestamp": "2026-08-20T12:00:00",
                    "end_timestamp": "2026-08-20T11:59:59",
                },
            )

        self.assertEqual(response.status_code, 400)
        self.assertNotIn("attachment", response.headers.get("Content-Disposition", ""))
        self.assertIn(b"Correct the export period", response.data)
        self.assertEqual(cursor.execute.call_count, 1)  # membership check only

    def test_csv_has_required_columns_values_formatting_and_duration(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Project, Alpha", "collaborator", None)
        start = datetime(2026, 8, 10, 9, 0, 5, tzinfo=NZ)
        end = start + timedelta(hours=1, minutes=30)
        cursor.fetchall.return_value = [
            (start, end, "casey", 'Review, "QA"', "Line one, line two")
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/export",
                data={
                    "start_timestamp": "2026-08-01T00:00:00",
                    "end_timestamp": "2026-08-31T23:59:59",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "text/csv")
        self.assertIn('attachment; filename="project-8-entries.csv"', response.headers["Content-Disposition"])

        rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(
            rows[0],
            [
                "Start Timestamp",
                "End Timestamp",
                "Project Name",
                "User",
                "Activity",
                "Description",
                "Duration",
            ],
        )
        self.assertEqual(
            rows[1],
            [
                "2026-08-10 09:00:05",
                "2026-08-10 10:30:05",
                "Project, Alpha",
                "casey",
                'Review, "QA"',
                "Line one, line two",
                "1.50",
            ],
        )

    def test_historical_entries_do_not_require_creator_to_be_current_member(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Alpha", "owner", None)
        start = datetime(2026, 7, 1, 8, 0, tzinfo=NZ)
        cursor.fetchall.return_value = [
            (start, start + timedelta(hours=2), "former.member", "Research", None),
            (start, start + timedelta(hours=1), "current.member", "Testing", "Done"),
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/export",
                data={
                    "start_timestamp": "2026-07-01T00:00:00",
                    "end_timestamp": "2026-07-02T00:00:00",
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn("former.member", body)
        self.assertIn("current.member", body)
        export_query = cursor.execute.call_args_list[-1].args[0]
        self.assertIn("INNER JOIN users", export_query)
        self.assertNotIn("project_members", export_query)

    def test_no_matching_entries_still_returns_header_only_csv(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Alpha", "viewer", None)
        cursor.fetchall.return_value = []

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/export",
                data={
                    "start_timestamp": "2026-08-01T00:00:00",
                    "end_timestamp": "2026-08-02T00:00:00",
                },
            )

        rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "Start Timestamp")
        self.assertEqual(rows[0][-1], "Duration")

    def test_non_member_is_denied_before_project_entries_are_queried(self):
        self.log_in(user_id=99, username="outsider")
        connection, cursor = self.connection()
        cursor.fetchone.return_value = None

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/export",
                data={
                    "start_timestamp": "2026-08-01T00:00:00",
                    "end_timestamp": "2026-08-31T23:59:59",
                },
            )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(cursor.execute.call_count, 1)
        membership_query = cursor.execute.call_args.args[0]
        self.assertIn("project_members", membership_query)
        self.assertNotIn("time_entries", membership_query)

    def test_project_page_has_export_link_for_viewer(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Alpha", "viewer", None)
        cursor.fetchall.return_value = []

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/8")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'href="/projects/8/export"', response.data)
        self.assertIn(b"Export CSV", response.data)

    def test_preview_shows_project_entries_without_downloading(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Alpha", "viewer", None)
        start = datetime(2026, 8, 10, 9, 0, tzinfo=NZ)
        cursor.fetchall.return_value = [
            (start, start + timedelta(hours=1, minutes=30), "casey", "Review", "Ready")
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/export",
                data={
                    "start_timestamp": "2026-08-01T00:00:00",
                    "end_timestamp": "2026-08-31T23:59:59",
                    "action": "preview",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Content-Disposition", response.headers)
        self.assertIn(b"Matching project entries", response.data)
        self.assertIn(b"casey", response.data)
        self.assertIn(b"Review", response.data)
        self.assertIn(b"1.50", response.data)


if __name__ == "__main__":
    unittest.main()
