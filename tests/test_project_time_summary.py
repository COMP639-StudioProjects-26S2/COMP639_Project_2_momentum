"""Automated tests for US21 personal project time summary."""

import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app


class ProjectTimeSummaryTests(unittest.TestCase):
    def setUp(self):
        """Create a fresh Flask test application before each test."""
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test",
            }
        )
        self.client = self.app.test_client()

    def sign_in(self, user_id=7):
        """Create a logged-in session for the requested test user."""
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "summary.user"

    @staticmethod
    def connection():
        """Return a mock PostgreSQL connection and cursor."""
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def test_anonymous_user_is_redirected_to_login(self):
        """A logged-out visitor cannot view another user's summary."""
        response = self.client.get("/project-summary")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"],
            "/login?next=/project-summary",
        )

    def test_summary_lists_eligible_projects_with_my_totals(self):
        """AC1, AC2, AC4 and AC5: Show eligible projects and my totals."""
        self.sign_in(user_id=7)
        connection, cursor = self.connection()

        # Each row represents: project_id, project_name, my total seconds.
        cursor.fetchall.return_value = [
            (15, "Owned project", 5400),
            (22, "Collaborated project", 0),
        ]

        with patch(
            "momentum.routes.time_entries.get_db",
            return_value=connection,
        ):
            response = self.client.get("/project-summary")

        self.assertEqual(response.status_code, 200)
        # Browsers collapse HTML whitespace when displaying the page.
        page_text = " ".join(response.get_data(as_text=True).split())

        self.assertIn("Owned project", page_text)
        self.assertIn("1.50", page_text)
        self.assertIn("Collaborated project", page_text)
        self.assertIn("0.00", page_text)

        # Both project cards display their totals in hours.
        self.assertEqual(page_text.count("hours"), 2)

        query, parameters = cursor.execute.call_args.args
        normalised_query = " ".join(query.split())

        # LEFT JOIN keeps projects that currently have no time entries.
        self.assertIn(
            "LEFT JOIN time_entries AS te",
            normalised_query,
        )

        # Only the signed-in user's entries may contribute to the total.
        self.assertIn(
            "AND te.user_id = %s",
            normalised_query,
        )

        # Viewer-only projects must be excluded.
        self.assertIn(
            "pm.role IN ('owner', 'collaborator')",
            normalised_query,
        )

        # Use the authenticated user as a query parameter for the hierarchy
        # label. Referencing pm.user_id in this aggregate SELECT would require
        # it in GROUP BY and causes PostgreSQL to reject the summary query.
        self.assertIn(
            "accessible_project_path(p.project_id, %s)",
            normalised_query,
        )
        self.assertNotIn(
            "accessible_project_path(p.project_id, pm.user_id)",
            normalised_query,
        )

        self.assertEqual(parameters, (7, 7, 7))


if __name__ == "__main__":
    unittest.main()
