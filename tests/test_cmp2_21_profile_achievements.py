"""Acceptance tests for CMP2-21 achievements displayed on profiles."""

import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from momentum import create_app


PROFILE_ROW = (
    7,
    "samuel",
    "samuel@example.com",
    "Samuel",
    "Ye",
    "Profile owner",
    None,
    "Pacific/Auckland",
)
UNLOCKED_AT = datetime(2026, 10, 7, 9, 30, tzinfo=timezone.utc)
ACHIEVEMENT_ROW = (
    "First Project",
    "Create your first project and begin organising your work.",
    "/static/images/achievements/folder-check.svg",
    UNLOCKED_AT,
)


class ProfileAchievementTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()

    def sign_in(self):
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "samuel"

    @staticmethod
    def connection(achievements):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = PROFILE_ROW
        cursor.fetchall.return_value = achievements
        return connection, cursor

    def test_earned_achievement_name_icon_and_unlock_date_appear_on_profile(self):
        self.sign_in()
        connection, cursor = self.connection([ACHIEVEMENT_ROW])

        with patch("momentum.routes.profile.get_db", return_value=connection):
            response = self.client.get("/profile")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Earned achievements", response.data)
        self.assertIn(b"First Project", response.data)
        self.assertIn(b"folder-check.svg", response.data)
        self.assertIn(b"Unlocked 07 Oct 2026", response.data)
        self.assertIn(b"profile-achievement-icon-tile", response.data)
        self.assertIn(b"View achievement details", response.data)
        achievement_query = cursor.execute.call_args_list[1].args[0]
        self.assertIn("ua.unlocked_at IS NOT NULL", achievement_query)

    def test_profile_privacy_limits_query_to_authenticated_owner(self):
        anonymous = self.client.get("/profile")
        self.assertEqual(anonymous.status_code, 302)
        self.assertEqual(anonymous.headers["Location"], "/login?next=/profile")

        self.sign_in()
        connection, cursor = self.connection([ACHIEVEMENT_ROW])
        with patch("momentum.routes.profile.get_db", return_value=connection):
            self.client.get("/profile")

        _query, parameters = cursor.execute.call_args_list[1].args
        self.assertEqual(parameters, (7,))

    def test_expired_subscription_does_not_hide_earned_achievements(self):
        self.sign_in()
        connection, cursor = self.connection([ACHIEVEMENT_ROW])

        with patch("momentum.routes.profile.get_db", return_value=connection):
            response = self.client.get("/profile")

        achievement_query = cursor.execute.call_args_list[1].args[0]
        self.assertNotIn("subscription_tier_at", achievement_query)
        self.assertNotIn("user_subscriptions", achievement_query)
        self.assertIn(b"First Project", response.data)

    def test_profile_without_achievements_has_suitable_empty_message(self):
        self.sign_in()
        connection, _cursor = self.connection([])

        with patch("momentum.routes.profile.get_db", return_value=connection):
            response = self.client.get("/profile")

        self.assertIn(b"No achievements earned yet", response.data)
        self.assertIn(b"your accomplishments will appear here", response.data)


if __name__ == "__main__":
    unittest.main()
