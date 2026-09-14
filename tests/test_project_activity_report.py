"""Automated tests for US22 project activity report."""

import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app


class ProjectActivityReportTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test",
            }
        )
        self.client = self.app.test_client()

    def sign_in(self, user_id=7):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "activity.user"

    @staticmethod
    def connection():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def test_owner_sees_own_time_grouped_by_activity(self):
        """AC1-AC5: Group and total only the current user's project time."""
        self.sign_in()
        connection, cursor = self.connection()

        cursor.fetchone.return_value = (
            15,
            "Owned project",
            "owner",
            None,
            None,
        )
        cursor.fetchall.return_value = [
            ("Development", 7200),
            ("Planning", 2700),
        ]

        with patch(
            "momentum.routes.projects.get_db",
            return_value=connection,
        ):
            response = self.client.get(
                "/projects/15/activity-report"
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Development", response.data)
        self.assertIn(b"2.00 hours", response.data)
        self.assertIn(b"Planning", response.data)
        self.assertIn(b"0.75 hours", response.data)
        self.assertIn(b"2.75 hours", response.data)
        self.assertIn(b"Time entries", response.data)
        self.assertIn(b"Timeline", response.data)
        self.assertIn(b"Activity report", response.data)
        self.assertIn(b'aria-current="page"', response.data)

        query, parameters = cursor.execute.call_args.args
        self.assertIn("GROUP BY te.activity", query)
        self.assertIn("te.user_id = %s", query)
        self.assertEqual(parameters, (15, 7))

    def test_collaborator_with_no_entries_sees_message(self):
        """AC6: An eligible user with no entries sees a no-data message."""
        self.sign_in()
        connection, cursor = self.connection()

        cursor.fetchone.return_value = (
            22,
            "Shared project",
            "collaborator",
            None,
            None,
        )
        cursor.fetchall.return_value = []

        with patch(
            "momentum.routes.projects.get_db",
            return_value=connection,
        ):
            response = self.client.get(
                "/projects/22/activity-report"
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            b"You have not recorded any time on this project.",
            response.data,
        )

    def test_viewer_is_denied(self):
        """AC7: A Viewer cannot access the activity report."""
        self.sign_in()
        connection, cursor = self.connection()

        cursor.fetchone.return_value = (
            22,
            "Shared project",
            "viewer",
            None,
            None,
        )

        with patch(
            "momentum.routes.projects.get_db",
            return_value=connection,
        ):
            response = self.client.get(
                "/projects/22/activity-report"
            )

        self.assertEqual(response.status_code, 403)

    def test_non_member_is_denied(self):
        """AC7: A non-member cannot access the activity report."""
        self.sign_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = None

        with patch(
            "momentum.routes.projects.get_db",
            return_value=connection,
        ):
            response = self.client.get(
                "/projects/99/activity-report"
            )

        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
