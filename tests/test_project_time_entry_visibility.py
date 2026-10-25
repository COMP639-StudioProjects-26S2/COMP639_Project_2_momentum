import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from momentum import create_app

PROJECT_ID = 101


class ProjectTimeEntryVisibilityTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        self.project_url = f"/projects/{PROJECT_ID}"
        self.entries_url = f"{self.project_url}/time-entries"

    def select_user(self, user_id):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = f"user-{user_id}"

    def test_every_current_role_can_view_all_entries(self):
        for role in ("owner", "collaborator", "viewer"):
            with self.subTest(role=role):
                self.select_user(1)
                connection = MagicMock()
                cursor = connection.cursor.return_value.__enter__.return_value
                cursor.fetchone.return_value = (101, "Shared project", role, "Demo")
                cursor.fetchall.return_value = []
                with patch("momentum.routes.projects.get_db", return_value=connection):
                    response = self.client.get(self.entries_url)
                self.assertEqual(response.status_code, 200)
                self.assertIn(role.title().encode(), response.data)

    def test_entries_use_new_schema_columns_and_newest_first(self):
        self.select_user(1)
        start = datetime(2026, 6, 1, 8, tzinfo=timezone.utc)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (101, "Shared project", "owner", "Demo")
        cursor.fetchall.return_value = [
            (1, 50, "former member", start, start + timedelta(minutes=90), "Testing", "Regression", [], "former.png", "silver")
        ]
        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get(self.entries_url)

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"former member", response.data)
        self.assertIn(b"/projects/101/users/50/image", response.data)
        self.assertIn(b"reward-border-silver", response.data)
        self.assertIn(b"1.50 hours", response.data)
        query = next(
            call.args[0]
            for call in cursor.execute.call_args_list
            if "FROM time_entries" in call.args[0]
        )
        self.assertIn("te.start_timestamp", query)
        self.assertIn("te.end_timestamp", query)
        self.assertIn("ORDER BY te.start_timestamp DESC", query)

    def test_non_member_receives_404_before_entry_query(self):
        self.select_user(2)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = None
        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get(self.entries_url)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(cursor.execute.call_count, 1)

    def test_anonymous_user_is_redirected_to_real_login(self):
        response = self.client.get(self.entries_url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"],
            f"/login?next={self.entries_url}",
        )

    def test_project_list_destination_uses_the_same_authenticated_session(self):
        self.select_user(1)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (101, "Shared project", "owner", "Demo")
        cursor.fetchall.return_value = []
        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get(self.project_url)

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Project time entries", response.data)
        self.assertIn(b'href="/projects/101/members"', response.data)

    def test_project_quick_update_only_for_own_globally_latest_entry(self):
        self.select_user(1)
        start = datetime(2026, 6, 1, 8, tzinfo=timezone.utc)
        for role, latest_id, author, expected in (
            ("owner", 12, 1, True), ("collaborator", 12, 1, True),
            ("viewer", 12, 1, False), ("owner", 13, 1, False),
            ("owner", 12, 2, False),
        ):
            with self.subTest(role=role, latest_id=latest_id, author=author):
                connection = MagicMock()
                cursor = connection.cursor.return_value.__enter__.return_value
                cursor.fetchone.return_value = (101, "Shared project", role, "Demo")
                cursor.fetchall.return_value = [
                    (12, author, "Member", start, start + timedelta(hours=1), "Planning", "Notes")
                ]
                latest = (latest_id, 101, "Shared project", start, start + timedelta(hours=1), "Planning", "Notes")
                with patch("momentum.routes.projects.get_db", return_value=connection), patch(
                    "momentum.routes.time_entries.most_recent_eligible_entry", return_value=latest
                ):
                    response = self.client.get(self.project_url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(b'data-bs-target="#quick-update-entry-12"' in response.data, expected)
                if expected:
                    self.assertIn(b"Start date and time", response.data)
                    self.assertIn(b'name="end_timestamp"', response.data)


if __name__ == "__main__":
    unittest.main()
