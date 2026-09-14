"""Focused SCRUM-53 tests for deleting a time entry."""

import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app


class DeleteTimeEntryTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()

    def sign_in(self, user_id=7):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.post("/time-entries/12/delete")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"],
            "/login?next=/time-entries/12/delete",
        )

    def test_get_cannot_delete_an_entry(self):
        self.sign_in()
        response = self.client.get("/time-entries/12/delete")
        self.assertEqual(response.status_code, 405)

    def test_author_with_write_access_can_delete(self):
        self.sign_in()
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (22,)

        with patch("momentum.routes.time_entries.get_db", return_value=connection):
            response = self.client.post("/time-entries/12/delete")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/projects/22")
        query, parameters = cursor.execute.call_args.args
        self.assertIn("DELETE FROM time_entries", query)
        self.assertIn("pm.role IN ('owner', 'collaborator')", query)
        self.assertEqual(parameters, (12, 7))
        connection.commit.assert_called_once()

    def test_other_users_or_inaccessible_entries_are_hidden(self):
        self.sign_in()
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = None

        with patch("momentum.routes.time_entries.get_db", return_value=connection):
            response = self.client.post("/time-entries/12/delete")

        self.assertEqual(response.status_code, 404)
        connection.commit.assert_not_called()
        connection.rollback.assert_called_once()


if __name__ == "__main__":
    unittest.main()
