"""Acceptance coverage for CMP2-18 daily and weekly goal progress."""

import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from momentum import create_app
from momentum.routes.tracking_goals import progress_item


class GoalProgressTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()

    def sign_in(self):
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "goal.viewer"

    @staticmethod
    def connection(tier="premium", rows=None):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (tier,)
        cursor.fetchall.return_value = rows or []
        return connection, cursor

    def test_anonymous_user_must_log_in(self):
        response = self.client.get("/goals/progress")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login?next=/goals/progress")

    def test_dashboard_shows_tracked_target_and_remaining_time(self):
        self.sign_in()
        rows = [
            (11, "daily", 120, date(2026, 10, 4), date(2026, 10, 5), 75),
            (12, "weekly", 600, date(2026, 9, 28), date(2026, 10, 5), 240),
        ]
        connection, cursor = self.connection(rows=rows)
        with patch("momentum.routes.tracking_goals.get_db", return_value=connection):
            response = self.client.get("/goals/progress")

        self.assertEqual(response.status_code, 200)
        for text in (
            b"Daily goal", b"Weekly goal", b"1h 15m", b"2h",
            b"45m remaining", b"4h", b"10h", b"6h remaining",
        ):
            self.assertIn(text, response.data)
        progress_query, parameters = cursor.execute.call_args_list[1].args
        self.assertIn("te.end_timestamp IS NOT NULL", progress_query)
        self.assertIn("te.end_timestamp > te.start_timestamp", progress_query)
        self.assertIn("NOT EXISTS", progress_query)
        self.assertEqual(parameters, (7, 7, 7))

    def test_completed_goal_caps_progress_and_has_clear_completed_state(self):
        self.sign_in()
        rows = [(11, "daily", 120, date(2026, 10, 4), date(2026, 10, 5), 165)]
        connection, _cursor = self.connection(rows=rows)
        with patch("momentum.routes.tracking_goals.get_db", return_value=connection):
            response = self.client.get("/goals/progress")

        self.assertIn(b"Complete", response.data)
        self.assertIn(b"100% complete", response.data)
        self.assertIn(b"Goal reached!", response.data)
        self.assertIn(b"0m", response.data)
        self.assertIn(b"without repeating the completion", response.data)
        self.assertNotIn(b"137%", response.data)

    def test_progress_is_derived_live_without_writing_rewards(self):
        item = progress_item(
            (11, "daily", 120, date(2026, 10, 4), date(2026, 10, 5), 180)
        )
        self.assertEqual(item["tracked_minutes"], 180)
        self.assertEqual(item["remaining_minutes"], 0)
        self.assertEqual(item["percentage"], 100)
        self.assertTrue(item["is_complete"])

    def test_paid_user_without_goals_gets_a_settings_prompt(self):
        self.sign_in()
        connection, _cursor = self.connection(rows=[])
        with patch("momentum.routes.tracking_goals.get_db", return_value=connection):
            response = self.client.get("/goals/progress")

        self.assertIn(b"Set your first tracking goal", response.data)
        self.assertIn(b'href="/goals/settings"', response.data)

    def test_free_user_is_gated_without_querying_progress(self):
        self.sign_in()
        connection, cursor = self.connection(tier="free")
        with patch("momentum.routes.tracking_goals.get_db", return_value=connection):
            response = self.client.get("/goals/progress")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"requires Trial or Premium", response.data)
        self.assertEqual(cursor.execute.call_count, 1)

    def test_account_menu_and_settings_link_to_progress(self):
        self.sign_in()
        connection, _cursor = self.connection(rows=[])
        with patch("momentum.routes.tracking_goals.get_db", return_value=connection):
            response = self.client.get("/goals/progress")

        self.assertIn(b'href="/goals/progress"', response.data)
        self.assertIn(b">Goal progress</a>", response.data)


if __name__ == "__main__":
    unittest.main()
