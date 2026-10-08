"""Acceptance tests for CMP2-19 weekday consistency streaks."""

import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app
from momentum.achievements import award_achievements
from momentum.streaks import fetch_streak_summary


class ConsistencyStreakTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "steady"

    def test_summary_uses_valid_completed_local_weekday_entries(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = (4, 9)

        result = fetch_streak_summary(cursor, 7)

        query, parameters = cursor.execute.call_args.args
        self.assertEqual(result, {"current": 4, "longest": 9})
        self.assertEqual(parameters, (7, 7))
        self.assertIn("te.end_timestamp IS NOT NULL", query)
        self.assertIn("te.end_timestamp > te.start_timestamp", query)
        self.assertIn("AT TIME ZONE u.timezone", query)
        self.assertIn("EXTRACT(ISODOW", query)
        self.assertIn("BETWEEN 1 AND 5", query)

    def test_calendar_skips_weekends_and_missing_weekdays_split_runs(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = (0, 5)

        fetch_streak_summary(cursor, 7)

        query = cursor.execute.call_args.args[0]
        self.assertIn("GENERATE_SERIES", query)
        self.assertIn("WHEN 6 THEN a.local_today - 1", query)
        self.assertIn("WHEN 7 THEN a.local_today - 2", query)
        self.assertIn("CASE WHEN qualifies THEN 0 ELSE 1 END", query)
        self.assertIn("MAX(sr.streak_length)", query)

    def test_current_streak_is_sent_to_configured_milestone_evaluator(self):
        connection = MagicMock()
        connection.cursor.return_value.fetchall.return_value = []

        award_achievements(connection, 7, "completed_time_entries", 22)

        query, parameters = connection.cursor.return_value.execute.call_args.args
        self.assertIn("'weekday_streak'::VARCHAR", query)
        self.assertIn("current_streak::NUMERIC", query)
        self.assertIn("cp.trigger_type = ad.trigger_type", query)
        self.assertEqual(parameters, (7, 7, 7, 7, 7, 7, 22))

    def test_active_subscriber_sees_current_and_longest_streaks(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = ("premium", True)
        cursor.fetchall.return_value = []

        with patch(
            "momentum.routes.achievement_catalogue.get_db", return_value=connection
        ), patch(
            "momentum.routes.achievement_catalogue.fetch_streak_summary",
            return_value={"current": 4, "longest": 9},
        ):
            response = self.client.get("/achievements/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Current streak", response.data)
        self.assertIn(b"4 <span>weekdays</span>", response.data)
        self.assertIn(b"Longest streak", response.data)
        self.assertIn(b"9 <span>weekdays</span>", response.data)

    def test_free_member_does_not_receive_subscriber_streak_summary(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = ("free", False)
        cursor.fetchall.return_value = []

        with patch(
            "momentum.routes.achievement_catalogue.get_db", return_value=connection
        ), patch(
            "momentum.routes.achievement_catalogue.fetch_streak_summary"
        ) as fetch:
            response = self.client.get("/achievements/")

        self.assertNotIn(b"Your tracking streak", response.data)
        fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
