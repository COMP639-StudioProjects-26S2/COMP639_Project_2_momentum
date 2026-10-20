import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app


class AddProjectMemberTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()

    def log_in_as_owner(self):
        with self.client.session_transaction() as session:
            session["user_id"] = 1
            session["username"] = "owner"

    @staticmethod
    def connection():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def test_owner_can_open_add_member_form(self):
        self.log_in_as_owner()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Alpha")
        cursor.fetchall.return_value = [(2, "casey")]

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.get("/projects/8/members/add")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"casey", response.data)
        self.assertIn(b"Add member", response.data)

    def test_non_owner_cannot_add_members(self):
        self.log_in_as_owner()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = None

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.get("/projects/8/members/add")

        self.assertEqual(response.status_code, 403)

    def test_owner_can_add_collaborator(self):
        self.log_in_as_owner()
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [
            (8, "Alpha"),
            (2, "casey"),
            (8,),
        ]

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/members/add",
                data={"user_id": "2", "role": "collaborator"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/projects/8/members")
        connection.commit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
