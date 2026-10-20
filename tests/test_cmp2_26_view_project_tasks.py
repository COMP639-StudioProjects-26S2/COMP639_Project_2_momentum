"""Acceptance tests for CMP2-26: view and prioritise project tasks."""

import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from momentum import create_app
from momentum.services.tasks import task_is_overdue


class ViewProjectTasksTests(unittest.TestCase):
    project_id = 8

    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        from unittest.mock import patch

        # Context processors retain the registered function, so inject template-only stubs.
        self.app.context_processor(
            lambda: {
                "metric_choices": lambda: [],
                "task_metric_target": lambda task_id: None,
                "metric_edit_allowed": lambda: True,
            }
        )

    def log_in(self, user_id=1, timezone="Pacific/Auckland"):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "member"
            session["timezone"] = timezone

    @staticmethod
    def connection(project_row, task_rows=()):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = project_row
        cursor.fetchall.return_value = task_rows
        return connection, cursor

    def test_current_viewer_can_see_task_details_and_assignee(self):
        self.log_in()
        connection, _cursor = self.connection(
            (self.project_id, "Alpha", "viewer", "Description", None, None, None),
            [
                (
                    17,
                    "Review draft",
                    "Check the introduction",
                    "in_progress",
                    date(2026, 9, 28),
                    None,
                    "michelle",
                    "andy",
                ),
                (
                    18,
                    "Publish report",
                    None,
                    "completed",
                    date(2026, 9, 20),
                    None,
                    "michelle",
                    None,
                ),
            ],
        )
        _cursor.fetchone.side_effect = [
            (self.project_id, "Alpha", "viewer", "Description", None, None, None),
            ("trial",),
        ]

        with (
            patch("momentum.routes.project_tasks.get_db", return_value=connection),
            patch("momentum.routes.project_tasks.datetime") as mocked_datetime,
        ):
            mocked_datetime.now.return_value.date.return_value = date(2026, 9, 29)
            response = self.client.get(f"/projects/{self.project_id}/tasks")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Activity", response.data)
        self.assertIn(b"Scheduled date", response.data)
        self.assertIn(b">Tasks</a>", response.data)
        self.assertNotIn(b">Task work</a>", response.data)
        self.assertIn(b"Review draft", response.data)
        self.assertIn(b"Check the introduction", response.data)
        self.assertIn(b"michelle", response.data)
        self.assertIn(b"andy", response.data)
        self.assertIn(b"Overdue", response.data)
        # Completed tasks are never labelled overdue, even for an old date.
        self.assertEqual(response.data.count(b"Overdue"), 1)

    def test_non_member_is_blocked_from_task_list(self):
        self.log_in()
        connection, cursor = self.connection(None)

        with patch("momentum.routes.project_tasks.get_db", return_value=connection):
            response = self.client.get(f"/projects/{self.project_id}/tasks")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(cursor.execute.call_count, 1)

    def test_query_prioritises_unfinished_scheduled_tasks_then_completed(self):
        self.log_in()
        connection, cursor = self.connection(
            (self.project_id, "Alpha", "owner", "Description", None, None, None)
        )
        cursor.fetchone.side_effect = [
            (self.project_id, "Alpha", "owner", "Description", None, None, None),
            ("trial",),
        ]

        with patch("momentum.routes.project_tasks.get_db", return_value=connection):
            response = self.client.get(f"/projects/{self.project_id}/tasks")

        self.assertEqual(response.status_code, 200)
        list_query = cursor.execute.call_args_list[2].args[0]
        self.assertIn("task.status IN ('pending', 'in_progress')", list_query)
        self.assertIn("task.due_date NULLS LAST", list_query)

    def test_only_unfinished_scheduled_past_tasks_are_overdue(self):
        today = date(2026, 9, 29)
        self.assertTrue(
            task_is_overdue({"status": "pending", "due_date": date(2026, 9, 28)}, today)
        )
        self.assertFalse(
            task_is_overdue(
                {"status": "completed", "due_date": date(2026, 9, 28)}, today
            )
        )
        self.assertFalse(
            task_is_overdue({"status": "in_progress", "due_date": None}, today)
        )
        self.assertFalse(
            task_is_overdue({"status": "pending", "due_date": date(2026, 9, 29)}, today)
        )


if __name__ == "__main__":
    unittest.main()
