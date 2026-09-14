import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app


class ProjectPrivacyTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()

    def log_in(self, user_id=1):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "owner"

    @staticmethod
    def connection_with_row(row):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = row
        return connection

    def test_member_can_view_their_project_details(self):
        self.log_in()
        connection = self.connection_with_row((8, "Private project", "owner"))

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/8")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Private project", response.data)

    def test_non_member_cannot_view_private_project_details(self):
        self.log_in(user_id=99)
        connection = self.connection_with_row(None)

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/8")

        self.assertEqual(response.status_code, 403)

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get("/projects/8")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login?next=/projects/8")


if __name__ == "__main__":
    unittest.main()
