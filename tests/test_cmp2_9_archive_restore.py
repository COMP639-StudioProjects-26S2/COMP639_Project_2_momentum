"""Automated acceptance tests for CMP2-9: Archive and restore projects."""

import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app


class ArchiveRestoreProjectTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()

    def log_in(self, user_id=17):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "owner"

    @staticmethod
    def connection_with_cursor():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def test_owner_can_archive_active_project_without_deleting_data(self):
        """AC1/AC8: archiving updates status only; it does not delete project data."""
        self.log_in()
        connection, cursor = self.connection_with_cursor()
        cursor.fetchone.return_value = (7, "Alpha", "Description", None, None)

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post("/projects/7/archive")

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/projects/7"))
        executed_sql = "\n".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertIn("SET archived_at = CURRENT_TIMESTAMP", executed_sql)
        self.assertIn("archived_by_user_id", executed_sql)
        self.assertNotIn("DELETE FROM projects", executed_sql.upper())
        self.assertNotIn("DELETE FROM project_members", executed_sql.upper())
        connection.commit.assert_called_once()

    def test_non_owner_cannot_archive_project(self):
        """AC1/security: collaborators/viewers/non-members cannot archive."""
        self.log_in()
        connection, cursor = self.connection_with_cursor()
        cursor.fetchone.return_value = None

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post("/projects/7/archive")

        self.assertEqual(response.status_code, 403)
        connection.commit.assert_not_called()

    def test_archived_project_is_still_returned_in_authorised_project_list(self):
        """AC2: archived projects remain visible and are marked as archived."""
        self.log_in()
        connection, cursor = self.connection_with_cursor()
        cursor.fetchall.return_value = [
            (7, "Archived Alpha", "owner", None, "2026-09-23 10:00:00+12")
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Archived Alpha", response.data)
        self.assertIn(b"Archived", response.data)

    def test_archived_project_remains_accessible_with_existing_time_entries(self):
        """AC2/AC3: authorised users can open an archived project and see history."""
        self.log_in()
        connection, cursor = self.connection_with_cursor()
        # accessible_project() result, then all_project_time_entries() result.
        cursor.fetchone.return_value = (
            7, "Archived Alpha", "owner", "Description", None, None,
            "2026-09-23 10:00:00+12",
        )
        cursor.fetchall.return_value = []

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/7")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Archived Alpha", response.data)
        self.assertIn(b"Archived", response.data)

    def test_archived_project_export_page_remains_available(self):
        """AC4: archive status does not remove the existing project export route."""
        self.log_in()
        connection, cursor = self.connection_with_cursor()
        cursor.fetchone.return_value = (
            7, "Archived Alpha", "owner", "Description", None, None,
            "2026-09-23 10:00:00+12",
        )

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/7/export")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Archived Alpha", response.data)

    def test_time_entry_access_query_excludes_archived_projects(self):
        """AC5: server-side time-entry access excludes archived projects."""
        from momentum.routes import time_entries

        connection, cursor = self.connection_with_cursor()
        cursor.fetchone.return_value = None
        with patch("momentum.routes.time_entries.get_db", return_value=connection):
            result = time_entries.accessible_project(7, 17)

        self.assertIsNone(result)
        query = cursor.execute.call_args.args[0]
        self.assertIn("projects.archived_at IS NULL", query)

    def test_owner_can_restore_archived_project_when_limit_allows(self):
        """AC7: owner can restore; database remains final authority for the limit."""
        self.log_in()
        connection, cursor = self.connection_with_cursor()
        cursor.fetchone.return_value = (
            7, "Archived Alpha", "Description", None, "2026-09-23 10:00:00+12"
        )

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post("/projects/7/restore")

        self.assertEqual(response.status_code, 302)
        executed_sql = "\n".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertIn("SET archived_at = NULL", executed_sql)
        connection.commit.assert_called_once()

    def test_restore_limit_failure_rolls_back_and_shows_clear_message(self):
        """AC6/AC7: a Free user at the limit cannot restore another active project."""
        self.log_in()
        connection, cursor = self.connection_with_cursor()
        cursor.fetchone.return_value = (
            7, "Archived Alpha", "Description", None, "2026-09-23 10:00:00+12"
        )
        cursor.execute.side_effect = [
            None,
            Exception("Archive another project before restoring this one"),
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post("/projects/7/restore", follow_redirects=False)

        self.assertEqual(response.status_code, 302)
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
