"""Focused SCRUM-48 tests using a mocked PostgreSQL connection."""

import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app


class TimeEntryTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        self.form = {
            "entry_date": "2026-08-14",
            "end_date": "2026-08-14",
            "start_time": "09:00",
            "end_time": "10:30",
            "activity": "Team planning",
            "description": "",
        }

    def sign_in(self, user_id=7):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "demo_user_07"

    def database_with_access(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (22, "Shared development project 01", "collaborator")
        return connection, cursor

    def test_anonymous_user_is_sent_to_login(self):
        response = self.client.get("/projects/22/time-entries/new")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login")

    def test_member_can_view_time_entry_form(self):
        self.sign_in()
        connection, _cursor = self.database_with_access()
        with patch("momentum.routes.time_entries.get_db", return_value=connection):
            response = self.client.get("/projects/22/time-entries/new")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Start time", response.data)
        self.assertIn(b"Start date", response.data)
        self.assertIn(b"End date", response.data)
        self.assertIn(b"optional", response.data)
        self.assertIn(b'href="/projects/22">Cancel</a>', response.data)

    def test_viewer_or_non_member_is_denied(self):
        self.sign_in()
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = None
        with patch(
            "momentum.routes.time_entries.get_db",
            return_value=connection,
        ):
            response = self.client.get(
                "/projects/22/time-entries/new"
            )
        self.assertEqual(response.status_code, 403)

    def test_blank_activity_is_rejected_without_insert(self):
        self.sign_in()
        connection, cursor = self.database_with_access()
        with patch("momentum.routes.time_entries.get_db", return_value=connection):
            response = self.client.post(
                "/projects/22/time-entries/new", data=self.form | {"activity": "  "}
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Enter an activity", response.data)
        self.assertEqual(cursor.execute.call_count, 1)

    def test_end_at_or_before_start_is_rejected_without_insert(self):
        self.sign_in()
        connection, cursor = self.database_with_access()
        with patch("momentum.routes.time_entries.get_db", return_value=connection):
            response = self.client.post(
                "/projects/22/time-entries/new",
                data=self.form | {"end_time": "09:00"},
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"End time must be later", response.data)
        self.assertEqual(cursor.execute.call_count, 1)

    def test_overlapping_entry_is_rejected_without_insert(self):
        """SCRUM-50 rejects a conflict before attempting the INSERT."""
        self.sign_in()
        connection, cursor = self.database_with_access()

        with patch(
            "momentum.routes.time_entries.get_db",
            return_value=connection,
        ):
            with patch(
                "momentum.routes.time_entries.has_overlapping_time_entry",
                return_value=True,
            ):
                response = self.client.post(
                    "/projects/22/time-entries/new",
                    data=self.form,
                )

        self.assertEqual(response.status_code, 409)
        self.assertIn(b"conflicts with an existing entry", response.data)

        # Only the project-access query ran; no INSERT was attempted.
        self.assertEqual(cursor.execute.call_count, 1)
        connection.commit.assert_not_called()

    def test_valid_entry_is_inserted_for_current_user_and_project(self):
        self.sign_in()
        connection, cursor = self.database_with_access()

        with patch(
            "momentum.routes.time_entries.get_db",
            return_value=connection,
        ):
            with patch(
                "momentum.routes.time_entries.has_overlapping_time_entry",
                return_value=False,
            ):
                response = self.client.post(
                    "/projects/22/time-entries/new",
                    data=self.form,
                )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/projects/22")
        connection.commit.assert_called_once()
        query, values = cursor.execute.call_args.args
        self.assertIn("INSERT INTO time_entries", query)
        self.assertEqual(values[0:2], (22, 7))
        self.assertIsNone(values[-1])

    def test_overnight_entry_uses_a_later_end_date(self):
        self.sign_in()
        connection, cursor = self.database_with_access()
        overnight_form = self.form | {
            "entry_date": "2026-08-14",
            "start_time": "22:30",
            "end_date": "2026-08-15",
            "end_time": "01:00",
        }

        with patch(
            "momentum.routes.time_entries.get_db", return_value=connection
        ):
            with patch(
                "momentum.routes.time_entries.has_overlapping_time_entry",
                return_value=False,
            ):
                response = self.client.post(
                    "/projects/22/time-entries/new", data=overnight_form
                )

        self.assertEqual(response.status_code, 302)
        _query, values = cursor.execute.call_args.args
        self.assertLess(values[2], values[3])


if __name__ == "__main__":
    unittest.main()
