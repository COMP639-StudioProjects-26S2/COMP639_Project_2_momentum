import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app
from momentum.achievements import award_achievements


class AutomaticAchievementTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()

    def sign_in(self, user_id=7):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "achiever"

    def test_evaluator_updates_active_progress_and_returns_new_awards(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value
        cursor.fetchall.return_value = [
            (
                3,
                "First Project",
                "Create your first project.",
                10,
                "/static/images/achievements/folder-check.svg",
            )
        ]

        result = award_achievements(connection, 7, "owned_projects", project_id=22)

        query, values = cursor.execute.call_args.args
        self.assertIn("AND ad.is_active", query)
        self.assertIn("subscription_tier_at(%s)", query)
        self.assertIn("eu.tier IN ('trial', 'premium')", query)
        self.assertIn("cp.trigger_type = ad.trigger_type", query)
        self.assertIn("ON CONFLICT (user_id, achievement_id) DO UPDATE", query)
        self.assertIn("COALESCE", query)
        self.assertEqual(values, (7, 7, 7, 7, 22))
        self.assertEqual(
            result,
            [
                {
                    "achievement_id": 3,
                    "name": "First Project",
                    "reason": "Create your first project.",
                    "points": 10,
                    "icon_path": "/static/images/achievements/folder-check.svg",
                }
            ],
        )
        cursor.close.assert_called_once()

    def test_completed_entry_trigger_counts_only_the_current_user(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value
        cursor.fetchall.return_value = []

        award_achievements(connection, 9, "completed_time_entries", 31)

        query, values = cursor.execute.call_args.args
        self.assertIn("FROM time_entries", query)
        self.assertIn("WHERE te.user_id = %s", query)
        self.assertEqual(values[0:2], (9, 9))

    def test_time_entry_event_calculates_all_starter_progress(self):
        connection = MagicMock()
        connection.cursor.return_value.fetchall.return_value = []

        award_achievements(connection, 9, "completed_time_entries", 31)

        query = connection.cursor.return_value.execute.call_args.args[0]
        self.assertIn("CHAR_LENGTH(BTRIM", query)
        self.assertIn(">= 20", query)
        self.assertIn("SUM(EXTRACT(EPOCH", query)
        self.assertIn("COUNT(DISTINCT project_id)", query)
        self.assertIn("COUNT(DISTINCT local_date)", query)
        self.assertIn("DATE_TRUNC('week'", query)
        self.assertIn("AT TIME ZONE u.timezone", query)
        self.assertIn("AS trigger_type", query)
        self.assertIn("AS progress_value", query)
        for trigger in (
            "meaningful_descriptions",
            "tracked_minutes",
            "distinct_projects_tracked",
            "distinct_tracking_days",
            "weekly_distinct_tracking_days",
        ):
            self.assertIn(trigger, query)

    def test_free_accounts_are_excluded_by_the_effective_tier_gate(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value
        cursor.fetchall.return_value = []

        result = award_achievements(connection, 15, "owned_projects", 44)

        query, values = cursor.execute.call_args.args
        self.assertIn("subscription_tier_at(%s)", query)
        self.assertIn("IN ('trial', 'premium')", query)
        self.assertNotIn("tier <> 'free'", query)
        self.assertEqual(values[0], 15)
        self.assertEqual(result, [])

    def test_unknown_trigger_is_rejected_without_touching_database(self):
        connection = MagicMock()
        with self.assertRaises(ValueError):
            award_achievements(connection, 7, "unsupported_event")
        connection.cursor.assert_not_called()

    def test_project_creation_awards_before_the_single_commit(self):
        self.sign_in()
        connection = MagicMock()
        route_cursor = connection.cursor.return_value.__enter__.return_value
        route_cursor.fetchone.side_effect = [None, (22,)]
        unlocked = [{"achievement_id": 3, "name": "First Project", "points": 10}]

        with (
            patch("momentum.routes.projects.get_db", return_value=connection),
            patch(
                "momentum.routes.projects.award_achievements", return_value=unlocked
            ) as award,
        ):
            response = self.client.post(
                "/projects/create",
                data={"name": "Launch", "description": "Ship it"},
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 302)
        award.assert_called_once_with(connection, 7, "owned_projects", project_id=22)
        connection.commit.assert_called_once()

    def test_time_entry_creation_awards_for_the_entry_author(self):
        self.sign_in()
        connection = MagicMock()
        route_cursor = connection.cursor.return_value.__enter__.return_value
        route_cursor.fetchone.return_value = (22, "Launch", "collaborator")

        with (
            patch("momentum.routes.time_entries.get_db", return_value=connection),
            patch(
                "momentum.routes.time_entries.has_overlapping_time_entry",
                return_value=False,
            ),
            patch(
                "momentum.routes.time_entries.award_achievements", return_value=[]
            ) as award,
        ):
            response = self.client.post(
                "/projects/22/time-entries/new",
                data={
                    "entry_date": "2026-09-25",
                    "end_date": "2026-09-25",
                    "start_time": "09:00",
                    "end_time": "10:00",
                    "activity": "Planning",
                    "description": "",
                },
            )

        self.assertEqual(response.status_code, 302)
        award.assert_called_once_with(
            connection, 7, "completed_time_entries", project_id=22
        )
        connection.commit.assert_called_once()

    def test_ownership_transfer_evaluates_the_new_owner(self):
        self.sign_in()
        connection = MagicMock()
        route_cursor = connection.cursor.return_value.__enter__.return_value
        route_cursor.fetchone.side_effect = [
            ("Launch", "owner"),
            (11, "new_owner"),
            (11,),
        ]

        with (
            patch("momentum.routes.project_members.get_db", return_value=connection),
            patch(
                "momentum.routes.project_members.award_achievements", return_value=[]
            ) as award,
        ):
            response = self.client.post(
                "/projects/22/transfer-ownership",
                data={"user_id": "11"},
            )

        self.assertEqual(response.status_code, 302)
        award.assert_called_once_with(connection, 11, "owned_projects", project_id=22)
        connection.commit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
