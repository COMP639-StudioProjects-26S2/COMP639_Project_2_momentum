"""Acceptance tests for CMP2-15 achievement catalogue and progress."""

import unittest
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import MagicMock, patch

from momentum import create_app
from momentum.routes.achievement_catalogue import catalogue_item


UNLOCKED_AT = datetime(2026, 9, 20, 10, 0, tzinfo=timezone.utc)
EARNED_ROW = (
    1, "first_project", "First Project", "Create your first project.",
    "/static/images/achievements/folder-check.svg", "owned_projects",
    Decimal("1"), 10, True, Decimal("1"), UNLOCKED_AT,
)
PROGRESS_ROW = (
    2, "detailed_tracker", "Detailed Tracker", "Complete ten entries.",
    "/static/images/achievements/calendar2-check.svg", "completed_time_entries",
    Decimal("10"), 25, True, Decimal("4"), None,
)
LOCKED_ROW = (
    3, "ten_hours", "Ten Hours Tracked", "Track ten hours.",
    "/static/images/achievements/stopwatch.svg", "tracked_minutes",
    Decimal("600"), 40, True, Decimal("0"), None,
)


class AchievementCatalogueTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()

    def sign_in(self):
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "achiever"

    @staticmethod
    def connection(subscription_row, achievements, streaks=(0, 0)):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [subscription_row, streaks]
        cursor.fetchall.return_value = achievements
        return connection, cursor

    def test_anonymous_user_is_sent_to_login(self):
        response = self.client.get("/achievements/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login?next=/achievements/")

    def test_active_subscriber_sees_catalogue_status_progress_and_unlock_date(self):
        self.sign_in()
        connection, cursor = self.connection(
            ("premium", True), [EARNED_ROW, PROGRESS_ROW, LOCKED_ROW]
        )
        with patch(
            "momentum.routes.achievement_catalogue.get_db", return_value=connection
        ):
            response = self.client.get("/achievements/")

        self.assertEqual(response.status_code, 200)
        for text in (
            b"First Project", b"Detailed Tracker", b"Ten Hours Tracked",
            b"Earned", b"In progress", b"Locked", b"20 Sep 2026",
            b"4 / 10", b"40%", b"10 points",
            b"Current streak", b"Longest streak",
        ):
            self.assertIn(text, response.data)
        query, parameters = cursor.execute.call_args.args
        self.assertIn("ad.is_active OR ua.unlocked_at IS NOT NULL", query)
        self.assertEqual(parameters, (7, True))

    def test_expired_user_sees_earned_history_without_available_catalogue(self):
        self.sign_in()
        retired_earned = (*EARNED_ROW[:8], False, *EARNED_ROW[9:])
        connection, cursor = self.connection(("free", True), [retired_earned])
        with patch(
            "momentum.routes.achievement_catalogue.get_db", return_value=connection
        ):
            response = self.client.get("/achievements/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Your progress is paused", response.data)
        self.assertIn(b"First Project", response.data)
        self.assertIn(b"Retired", response.data)
        self.assertNotIn(b"Challenges ahead", response.data)
        _query, parameters = cursor.execute.call_args.args
        self.assertEqual(parameters, (7, False))

    def test_free_user_without_history_sees_plan_prompt(self):
        self.sign_in()
        connection, _cursor = self.connection(("free", False), [])
        with patch(
            "momentum.routes.achievement_catalogue.get_db", return_value=connection
        ):
            response = self.client.get("/achievements/")

        self.assertIn(b"Start your achievement journey", response.data)
        self.assertIn(b'href="/subscription/plans"', response.data)

    def test_progress_is_capped_and_requirement_uses_existing_metric_label(self):
        item = catalogue_item((*PROGRESS_ROW[:9], Decimal("12"), None))
        self.assertEqual(item["progress_percentage"], 100)
        self.assertEqual(item["requirement"], "Completed time entries")

    def test_navigation_links_to_member_catalogue(self):
        self.sign_in()
        connection, _cursor = self.connection(("premium", True), [])
        with patch(
            "momentum.routes.achievement_catalogue.get_db", return_value=connection
        ):
            response = self.client.get("/achievements/")
        self.assertIn(b'href="/achievements/"', response.data)
        self.assertIn(b">My achievements</a>", response.data)
        self.assertNotIn(b">Achievements</a>", response.data)

    def test_latest_earned_badge_appears_beside_account_name(self):
        self.sign_in()
        connection, _cursor = self.connection(("premium", True), [EARNED_ROW])
        with patch(
            "momentum.routes.achievement_catalogue.get_db", return_value=connection
        ):
            response = self.client.get("/achievements/")

        self.assertIn(b"account-achievement-badge", response.data)
        self.assertIn(b"Latest achievement: First Project", response.data)
        self.assertIn(b"folder-check.svg", response.data)

    def test_latest_earned_badge_remains_visible_on_other_pages(self):
        self.sign_in()
        with self.client.session_transaction() as session:
            session["recent_achievement"] = {
                "name": "First Project",
                "icon_path": "/static/images/achievements/folder-check.svg",
            }

        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        with patch(
            "momentum.routes.subscription_plans.get_db",
            return_value=connection,
        ):
            response = self.client.get("/subscription/plans")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"account-achievement-badge", response.data)
        self.assertIn(b"Latest achievement: First Project", response.data)
        self.assertIn(b"folder-check.svg", response.data)


if __name__ == "__main__":
    unittest.main()
