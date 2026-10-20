import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app


class ViewProjectMembersTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()

    def log_in(self, user_id=1, username="owner"):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = username

    @staticmethod
    def connection():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def test_owner_collaborator_and_viewer_can_see_all_current_members(self):
        for role in ("Owner", "Collaborator", "Viewer"):
            with self.subTest(role=role):
                self.log_in()
                connection, cursor = self.connection()
                cursor.fetchone.return_value = (8, "Alpha", role)
                cursor.fetchall.return_value = [
                    (1, "owner", "Owner"),
                    (2, "casey", "Collaborator"),
                    (3, "riley", "Viewer"),
                ]

                with patch(
                    "momentum.routes.project_members.get_db", return_value=connection
                ):
                    response = self.client.get("/projects/8/members")

                self.assertEqual(response.status_code, 200)
                for expected in (
                    b"owner",
                    b"casey",
                    b"riley",
                    b"Owner",
                    b"Collaborator",
                    b"Viewer",
                ):
                    self.assertIn(expected, response.data)

    def test_project_list_links_every_role_to_current_members(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchall.return_value = [
            (8, "Owned project", "Owner"),
            (9, "Shared project", "Collaborator"),
            (10, "Viewed project", "Viewer"),
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects")

        self.assertEqual(response.status_code, 200)
        for project_id in (8, 9, 10):
            self.assertIn(
                f'href="/projects/{project_id}/members"'.encode(), response.data
            )
        self.assertEqual(response.data.count(b"View members"), 3)

    def test_refresh_uses_current_memberships_and_roles(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [
            (8, "Alpha", "Owner"),
            (8, "Alpha", "Owner"),
        ]
        cursor.fetchall.side_effect = [
            [(1, "owner", "Owner"), (2, "former-member", "Viewer")],
            [(1, "owner", "Owner"), (3, "new-access-user", "Collaborator")],
        ]

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            first_response = self.client.get("/projects/8/members")
            second_response = self.client.get("/projects/8/members")

        self.assertIn(b"former-member", first_response.data)
        self.assertNotIn(b"new-access-user", first_response.data)
        self.assertNotIn(b"former-member", second_response.data)
        self.assertIn(b"new-access-user", second_response.data)
        self.assertIn(b"Collaborator", second_response.data)

        executed_sql = " ".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertIn("FROM project_members", executed_sql)
        self.assertNotIn("time_entries", executed_sql)

    def test_non_member_is_denied(self):
        self.log_in(user_id=99, username="outsider")
        connection, cursor = self.connection()
        cursor.fetchone.return_value = None

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.get("/projects/8/members")

        self.assertEqual(response.status_code, 403)

    def test_anonymous_user_is_sent_to_login(self):
        response = self.client.get("/projects/8/members")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"], "/login?next=/projects/8/members"
        )


if __name__ == "__main__":
    unittest.main()
