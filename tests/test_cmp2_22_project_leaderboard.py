"""Acceptance tests for CMP2-22 project achievement leaderboard."""

import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from momentum import create_app


PROJECT_ROW = (
    42, "Launch", "collaborator", "Shared launch project", None,
    datetime(2026, 9, 1, tzinfo=timezone.utc), None,
)
LEADERBOARD_ROWS = [
    (7, "alex", "Alex", "Morgan", "owner", 70, 3,
     datetime(2026, 9, 5, tzinfo=timezone.utc)),
    (9, "bea", "Bea", "Ng", "collaborator", 45, 2,
     datetime(2026, 9, 6, tzinfo=timezone.utc)),
    (11, "casey", None, None, "viewer", 0, 0, None),
]


class ProjectLeaderboardTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()

    def sign_in(self, user_id=9):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "bea"

    @staticmethod
    def connection(project_row, leaderboard_rows=()):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = project_row
        cursor.fetchall.return_value = leaderboard_rows
        return connection, cursor

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get("/projects/42/leaderboard")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login?next=/projects/42/leaderboard")

    def test_non_member_cannot_view_project_leaderboard(self):
        self.sign_in(user_id=99)
        connection, _cursor = self.connection(None)
        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/42/leaderboard")
        self.assertEqual(response.status_code, 403)

    def test_current_members_are_ranked_by_all_earned_achievement_points(self):
        self.sign_in()
        connection, cursor = self.connection(PROJECT_ROW, LEADERBOARD_ROWS)
        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/42/leaderboard")

        self.assertEqual(response.status_code, 200)
        self.assertLess(response.data.index(b"Alex Morgan"), response.data.index(b"Bea Ng"))
        query, parameters = cursor.execute.call_args_list[1].args
        self.assertEqual(parameters, (42,))
        self.assertIn("INNER JOIN users", query)
        self.assertNotIn("ua.project_id = pm.project_id", query)
        self.assertIn("SUM(ad.points)", query)
        self.assertNotIn("time_entries", query)

    def test_rules_and_tie_breakers_are_clearly_stated(self):
        self.sign_in()
        connection, _cursor = self.connection(PROJECT_ROW, LEADERBOARD_ROWS)
        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/42/leaderboard")

        for text in (b"all eligible achievement points", b"not hours worked", b"more achievements", b"earliest earned achievement", b"then username"):
            self.assertIn(text, response.data)

    def test_expired_users_keep_points_and_removed_users_are_excluded(self):
        self.sign_in()
        connection, cursor = self.connection(PROJECT_ROW, LEADERBOARD_ROWS)
        with patch("momentum.routes.projects.get_db", return_value=connection):
            self.client.get("/projects/42/leaderboard")

        query = cursor.execute.call_args_list[1].args[0]
        self.assertNotIn("subscription_tier_at", query)
        self.assertNotIn("user_subscriptions", query)
        self.assertIn("FROM project_members AS pm", query)
        self.assertIn("ua.unlocked_at IS NOT NULL", query)

    def test_project_tabs_link_to_leaderboard_for_every_member_role(self):
        self.sign_in()
        connection, _cursor = self.connection(PROJECT_ROW, LEADERBOARD_ROWS)
        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/42/leaderboard")

        self.assertIn(b'href="/projects/42/leaderboard"', response.data)
        self.assertIn(b">Leaderboard</a>", response.data)
        self.assertIn(b'aria-current="page"', response.data)


if __name__ == "__main__":
    unittest.main()
