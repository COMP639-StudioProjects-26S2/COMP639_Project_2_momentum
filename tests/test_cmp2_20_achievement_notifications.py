"""Acceptance tests for CMP2-20 achievement unlock notifications."""

import unittest

from flask import render_template

from momentum import create_app
from momentum.achievements import (
    award_achievements,
    queue_achievement_notifications,
)
from unittest.mock import MagicMock


FIRST_PROJECT = {
    "achievement_id": 1,
    "name": "First Project",
    "reason": "Create your first project and begin organising your work.",
    "icon_path": "/static/images/achievements/folder-check.svg",
    "points": 10,
}
FIRST_ENTRY = {
    "achievement_id": 2,
    "name": "First Time Entry",
    "reason": "Complete your first valid time entry.",
    "icon_path": "/static/images/achievements/clock-history.svg",
    "points": 10,
}


class AchievementNotificationTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})

        @self.app.get("/_notification-test")
        def notification_test_page():
            return render_template("base.html")

        @self.app.post("/_notification-test/one")
        def queue_one_notification():
            queue_achievement_notifications([FIRST_PROJECT])
            return render_template("base.html")

        @self.app.post("/_notification-test/many")
        def queue_many_notifications():
            queue_achievement_notifications([FIRST_PROJECT, FIRST_ENTRY])
            return render_template("base.html")

        self.client = self.app.test_client()

    def test_unlock_notification_shows_name_icon_reason_and_catalogue_link(self):
        response = self.client.post("/_notification-test/one")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Achievement unlocked", response.data)
        self.assertIn(b"First Project", response.data)
        self.assertIn(b"folder-check.svg", response.data)
        self.assertIn(b"Create your first project", response.data)
        self.assertIn(b'href="/achievements/"', response.data)
        self.assertIn(b"achievement-fireworks", response.data)
        self.assertEqual(response.data.count(b"achievement-firework-burst achievement-firework-burst-"), 3)

    def test_notification_is_consumed_after_it_is_displayed_once(self):
        first = self.client.post("/_notification-test/one")
        second = self.client.get("/_notification-test")

        self.assertIn(b"Achievement unlocked", first.data)
        self.assertNotIn(b"Achievement unlocked", second.data)
        self.assertNotIn(b'<div class="achievement-fireworks"', second.data)

    def test_multiple_unlocks_are_grouped_and_displayed_clearly(self):
        response = self.client.post("/_notification-test/many")

        self.assertIn(b"You unlocked 2 achievements!", response.data)
        self.assertIn(b"First Project", response.data)
        self.assertIn(b"First Time Entry", response.data)
        self.assertEqual(response.data.count(b"achievement-notification-item"), 2)

    def test_unlock_transaction_records_notification_as_issued(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value
        cursor.fetchall.return_value = []

        award_achievements(connection, 7, "owned_projects", 22)

        query = cursor.execute.call_args.args[0]
        self.assertIn("notification_seen_at", query)
        self.assertIn("THEN EXCLUDED.notification_seen_at", query)
        self.assertIn("NOT was_unlocked", query)


if __name__ == "__main__":
    unittest.main()
