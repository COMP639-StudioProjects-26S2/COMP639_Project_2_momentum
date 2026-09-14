import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app


class ProjectListTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()

    def log_in(self, user_id=17):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "samuel"

    @staticmethod
    def connection_with_rows(rows):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = rows
        return connection, cursor

    def test_anonymous_user_is_required_to_log_in(self):
        response = self.client.get("/projects")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login?next=/projects")

    def test_list_shows_every_accessible_project_name_and_role(self):
        self.log_in()
        rows = [
            (1, "Alpha research", "Owner"),
            (2, "Beta build", "Collaborator"),
            (3, "Gamma review", "Viewer"),
        ]
        connection, cursor = self.connection_with_rows(rows)

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects")

        self.assertEqual(response.status_code, 200)
        for project_name, role in (
            (b"Alpha research", b"Owner"),
            (b"Beta build", b"Collaborator"),
            (b"Gamma review", b"Viewer"),
        ):
            self.assertIn(project_name, response.data)
            self.assertIn(role, response.data)
        for heading in (b"Projects I own", b"Projects I collaborate on", b"Projects I can view"):
            self.assertIn(heading, response.data)

        query, values = cursor.execute.call_args.args
        self.assertIn("WHERE pm.user_id = %s", query)
        self.assertIn("WHEN 'owner' THEN 1", query)
        self.assertIn("WHEN 'collaborator' THEN 2", query)
        self.assertEqual(values, (17,))

    def test_project_link_targets_details_and_time_tracker_route(self):
        self.log_in()
        list_connection, _cursor = self.connection_with_rows(
            [(8, "Dissertation", "Owner")]
        )

        with patch("momentum.routes.projects.get_db", return_value=list_connection):
            list_response = self.client.get("/projects")

        self.assertIn(b'href="/projects/8"', list_response.data)
        self.assertIn(b"details and time tracker", list_response.data)

    def test_list_reflects_added_and_removed_memberships_on_next_view(self):
        self.log_in()
        connection, cursor = self.connection_with_rows([])
        cursor.fetchall.side_effect = [
            [(1, "Existing project", "Viewer")],
            [(2, "New collaboration", "Collaborator")],
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection) as get_db:
            first_response = self.client.get("/projects")
            second_response = self.client.get("/projects")

        self.assertIn(b"Existing project", first_response.data)
        self.assertNotIn(b"New collaboration", first_response.data)
        self.assertNotIn(b"Existing project", second_response.data)
        self.assertIn(b"New collaboration", second_response.data)
        self.assertEqual(get_db.call_count, 2)
        self.assertEqual(cursor.execute.call_count, 2)

    def test_project_list_offers_create_project_link(self):
        """Logged-in users can open project creation from their project list."""
        self.log_in()
        connection, _cursor = self.connection_with_rows([])

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Create project", response.data)
        self.assertIn(b'href="/projects/create"', response.data)

    def test_empty_project_list_shows_helpful_message(self):
        self.log_in()
        connection, _cursor = self.connection_with_rows([])

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"No projects to show", response.data)
        self.assertIn(b"do not currently own, collaborate on, or view", response.data)


class ProjectCreationTests(unittest.TestCase):
    """Tests for the SCRUM-41 project creation feature."""

    def setUp(self):
        """Create a fresh Flask test client before each test."""
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-secret-key",
            }
        )
        self.client = self.app.test_client()

    def test_unauthenticated_user_is_redirected_to_login(self):
        """A user must log in before accessing the create-project page."""
        response = self.client.get("/projects/create")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login")

    def test_duplicate_name_normalises_legacy_whitespace(self):
        """Legacy seed spacing must not allow a duplicate owner project."""
        with self.client.session_transaction() as session:
            session["user_id"] = 17
            session["username"] = "owner"

        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (1,)

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/create",
                data={
                    "name": "  Individual   project   2  ",
                    "description": "Duplicate check",
                },
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"already own a project", response.data)

        duplicate_query, duplicate_values = cursor.execute.call_args.args
        self.assertIn("regexp_replace", duplicate_query)
        self.assertEqual(
            duplicate_values,
            (17, "Individual project 2"),
        )
        connection.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
