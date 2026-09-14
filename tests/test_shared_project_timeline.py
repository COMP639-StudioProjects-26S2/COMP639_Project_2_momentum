import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch

from momentum import create_app
from momentum.routes.projects import _split_entry_by_day


class SharedProjectTimelineTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()

    def log_in(self, user_id=7):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "project.user"

    @staticmethod
    def connection():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get("/projects/8/timeline")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"],
            "/login?next=/projects/8/timeline",
        )

    def test_non_member_is_forbidden_before_loading_timeline_data(self):
        self.log_in(user_id=99)
        connection, cursor = self.connection()
        cursor.fetchone.return_value = None

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/8/timeline")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(cursor.execute.call_count, 1)

    def test_current_members_are_listed_even_when_no_time_is_recorded(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (
            8,
            "Shared build",
            "viewer",
            "Project description",
            None,
            datetime(2026, 8, 1, 9, 0),
        )
        cursor.fetchall.side_effect = [
            [
                (7, "owner.user", "Owner", "User", "owner"),
                (11, "quiet.member", "", "", "viewer"),
            ],
            [],
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/8/timeline")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Shared build", response.data)
        self.assertIn(b"No time has been recorded on this project yet", response.data)
        self.assertIn(b"Owner User", response.data)
        self.assertIn(b"quiet.member", response.data)
        self.assertEqual(response.data.count(b"0.00 hours"), 2)

    def test_timeline_splits_multi_day_entries_and_totals_member_hours(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (
            8,
            "Shared build",
            "collaborator",
            "Project description",
            None,
            datetime(2026, 8, 1, 9, 0),
        )
        cursor.fetchall.side_effect = [
            [(7, "owner.user", "Owner", "User", "owner")],
            [
                (
                    21,
                    7,
                    "owner.user",
                    "Owner",
                    "User",
                    datetime(2026, 8, 1, 22, 0),
                    datetime(2026, 8, 3, 2, 0),
                    "Deployment",
                    "Release window",
                )
            ],
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/8/timeline")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"28.00 hours", response.data)
        self.assertIn(b"24.00 hours", response.data)
        self.assertIn(b"Owner", response.data)
        self.assertIn(b"Release window", response.data)
        self.assertIn(b"shared-timeline-list", response.data)
        self.assertIn(b'href="/projects/8"', response.data)
        self.assertIn(b"Time entries", response.data)
        self.assertIn(b"Timeline", response.data)
        self.assertIn(b"Activity report", response.data)
        self.assertIn(b'aria-current="page"', response.data)
        self.assertIn(b"01 Aug 2026", response.data)
        self.assertIn(b"02 Aug 2026", response.data)
        self.assertIn(b"03 Aug 2026", response.data)

    def test_split_entry_by_day_handles_more_than_one_midnight(self):
        entry = {
            "user_id": 7,
            "display_name": "Owner User",
            "start_timestamp": datetime(2026, 8, 1, 22, 0),
            "end_timestamp": datetime(2026, 8, 3, 2, 0),
            "activity": "Deployment",
            "description": None,
        }

        segments = _split_entry_by_day(entry)

        self.assertEqual(len(segments), 3)
        self.assertEqual([segment["duration_hours"] for segment in segments], [2.0, 24.0, 2.0])
        self.assertEqual(segments[0]["date_label"], "01 Aug 2026")
        self.assertEqual(segments[1]["date_label"], "02 Aug 2026")
        self.assertEqual(segments[2]["date_label"], "03 Aug 2026")


if __name__ == "__main__":
    unittest.main()
