"""Acceptance tests for CMP2-17 personal tracking goal settings."""

import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app
from momentum.routes.tracking_goals import goal_form


class TrackingGoalTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()

    def sign_in(self, user_id=7):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "goal.setter"

    @staticmethod
    def connection(tier="premium", goals=None):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (tier,)
        cursor.fetchall.return_value = goals or []
        return connection, cursor

    def test_anonymous_user_must_log_in(self):
        response = self.client.get("/goals/settings")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login?next=/goals/settings")

    def test_active_user_can_view_daily_and_weekly_private_settings(self):
        self.sign_in()
        connection, cursor = self.connection(
            goals=[(11, "daily", 90), (12, "weekly", 600)]
        )
        with patch("momentum.routes.tracking_goals.get_db", return_value=connection):
            response = self.client.get("/goals/settings")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Daily goal", response.data)
        self.assertIn(b"Weekly goal", response.data)
        self.assertIn(b'value="1.5"', response.data)
        self.assertIn(b'value="10"', response.data)
        query, parameters = cursor.execute.call_args_list[1].args
        self.assertIn("WHERE user_id = %s AND is_active", query)
        self.assertEqual(parameters, (7,))

    def test_daily_weekly_or_both_values_are_validated_with_safe_limits(self):
        daily, errors = goal_form(
            {"daily_enabled": "on", "daily_hours": "1.5", "weekly_hours": ""}
        )
        self.assertEqual(errors, [])
        self.assertEqual(daily["daily"]["target_minutes"], 90)
        self.assertFalse(daily["weekly"]["enabled"])

        both, errors = goal_form(
            {
                "daily_enabled": "on", "daily_hours": "2",
                "weekly_enabled": "on", "weekly_hours": "10",
            }
        )
        self.assertEqual(errors, [])
        self.assertEqual(both["weekly"]["target_minutes"], 600)

        for invalid in ("0", "-1", "24.5", "not-a-number", "0.333"):
            with self.subTest(invalid=invalid):
                _form, errors = goal_form(
                    {"daily_enabled": "on", "daily_hours": invalid}
                )
                self.assertTrue(errors)

    def test_new_user_can_create_both_goal_types(self):
        self.sign_in(user_id=7)
        connection, cursor = self.connection(goals=[])
        with patch("momentum.routes.tracking_goals.get_db", return_value=connection):
            response = self.client.post(
                "/goals/settings",
                data={
                    "daily_enabled": "on", "daily_hours": "1.5",
                    "weekly_enabled": "on", "weekly_hours": "8",
                },
            )

        self.assertEqual(response.status_code, 302)
        insert_calls = [
            call for call in cursor.execute.call_args_list
            if "INSERT INTO user_goals" in call.args[0]
        ]
        self.assertEqual(len(insert_calls), 2)
        self.assertEqual(insert_calls[0].args[1], (7, "daily", 90))
        self.assertEqual(insert_calls[1].args[1], (7, "weekly", 480))
        connection.commit.assert_called_once()

    def test_existing_goal_can_be_edited_and_other_goal_deactivated(self):
        self.sign_in(user_id=7)
        connection, cursor = self.connection(
            goals=[(11, "daily", 60), (12, "weekly", 600)]
        )
        with patch("momentum.routes.tracking_goals.get_db", return_value=connection):
            response = self.client.post(
                "/goals/settings",
                data={"daily_enabled": "on", "daily_hours": "2"},
            )

        self.assertEqual(response.status_code, 302)
        update_calls = [
            call for call in cursor.execute.call_args_list
            if "UPDATE user_goals" in call.args[0]
        ]
        self.assertEqual(update_calls[0].args[1], (120, 11, 7))
        self.assertIn("is_active = FALSE", update_calls[1].args[0])
        self.assertEqual(update_calls[1].args[1], (12, 7))

    def test_free_or_expired_user_cannot_create_or_edit_goals(self):
        self.sign_in()
        connection, cursor = self.connection(tier="free", goals=[(11, "daily", 60)])
        with patch("momentum.routes.tracking_goals.get_db", return_value=connection):
            get_response = self.client.get("/goals/settings")
            post_response = self.client.post(
                "/goals/settings",
                data={"daily_enabled": "on", "daily_hours": "2"},
            )

        self.assertEqual(get_response.status_code, 200)
        self.assertIn(b"saved goals are paused", get_response.data)
        self.assertEqual(post_response.status_code, 403)
        self.assertFalse(
            any(
                "INSERT INTO user_goals" in call.args[0]
                or "UPDATE user_goals" in call.args[0]
                for call in cursor.execute.call_args_list
            )
        )

    def test_account_menu_links_to_goal_settings(self):
        self.sign_in()
        connection, _cursor = self.connection()
        with patch("momentum.routes.tracking_goals.get_db", return_value=connection):
            response = self.client.get("/goals/settings")
        self.assertIn(b'href="/goals/settings"', response.data)
        self.assertIn(b">Tracking goals</a>", response.data)


if __name__ == "__main__":
    unittest.main()
