import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app


class EditProjectTests(unittest.TestCase):
    """Tests for US9: an Owner can edit project details."""

    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()

    def log_in(self, user_id=17):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "owner"

    @staticmethod
    def connection():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    @staticmethod
    def update_call(cursor):
        """Return the UPDATE call, or None when no project was changed."""
        for call in cursor.execute.call_args_list:
            query = call.args[0]
            if "UPDATE projects" in query:
                return call
        return None

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get("/projects/7/edit")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"],
            "/login?next=/projects/7/edit",
        )

    def test_owner_gets_form_prefilled_with_current_details(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (7, "Current name", "Current description")

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/7/edit")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'value="Current name"', response.data)
        self.assertIn(b"Current description", response.data)

    def test_non_owner_is_forbidden_without_changing_project(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = None

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/7/edit",
                data={"name": "Forbidden change", "description": "No"},
            )

        self.assertEqual(response.status_code, 403)
        self.assertIsNone(self.update_call(cursor))
        connection.commit.assert_not_called()

    def test_owner_can_update_name_and_clear_description(self):
        self.log_in()
        connection, cursor = self.connection()
        # First result confirms ownership; second confirms no duplicate name.
        cursor.fetchone.side_effect = [
            (7, "Old name", "Old description"),
            None,
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/7/edit",
                data={"name": "Updated name", "description": "   "},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/projects/7")
        update_call = self.update_call(cursor)
        self.assertIsNotNone(update_call)
        self.assertEqual(update_call.args[1], ("Updated name", None, 7))
        connection.commit.assert_called_once()

    def test_blank_name_is_rejected_without_changing_project(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (7, "Existing name", "Existing description")

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/7/edit",
                data={"name": "   ", "description": "Changed description"},
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Enter a project name.", response.data)
        self.assertIsNone(self.update_call(cursor))
        connection.commit.assert_not_called()

    def test_duplicate_owner_project_name_is_rejected(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [
            (7, "Existing name", "Existing description"),
            (1,),
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/7/edit",
                data={"name": "  Another   project  ", "description": "Changed"},
            )

        self.assertEqual(response.status_code, 400)
        # Legacy seed names and submitted names must use the same whitespace rules.
        duplicate_query, duplicate_values = cursor.execute.call_args_list[1].args
        self.assertIn("regexp_replace", duplicate_query)
        self.assertEqual(duplicate_values, (17, "Another project", 7))
        self.assertIn(b"already own another project", response.data)
        self.assertIsNone(self.update_call(cursor))
        connection.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
