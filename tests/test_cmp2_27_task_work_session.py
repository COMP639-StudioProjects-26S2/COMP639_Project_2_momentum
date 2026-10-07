"""Acceptance tests for CMP2-27 task timing and completion."""

import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import psycopg2

from momentum import create_app


STARTED_AT = datetime(2026, 9, 29, 8, 0, tzinfo=timezone.utc)
ENDED_AT = STARTED_AT + timedelta(hours=1, minutes=20)


class TaskWorkSessionTests(unittest.TestCase):
    project_id = 8
    task_id = 27

    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        from unittest.mock import patch
        # Context processors retain the registered function, so inject template-only stubs.
        self.app.context_processor(lambda: {"metric_choices": lambda: [], "task_metric_target": lambda task_id: None, "metric_edit_allowed": lambda: True})

    def log_in(self, user_id=4, role="collaborator"):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = user_id
            browser_session["username"] = "member"
            browser_session["timezone"] = "Pacific/Auckland"
            browser_session["subscription_status"] = "premium"
        return {
            "project_id": self.project_id,
            "name": "Alpha",
            "current_user_role": role,
            "description": "Project",
            "cover_image_path": None,
            "created_at": None,
            "archived_at": None,
            "is_archived": False,
        }

    @staticmethod
    def connection():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def task(self, status="pending", tier="premium"):
        return {
            "task_id": self.task_id,
            "project_id": self.project_id,
            "title": "Prepare client report",
            "description": "Include the September data.",
            "status": status,
            "deleted_at": None,
            "creator_tier": tier,
        }

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(f"/projects/{self.project_id}/task-work")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"],
            f"/login?next=/projects/{self.project_id}/task-work",
        )

    def test_completed_task_remains_visible_with_generated_entry_reference(self):
        project = self.log_in()
        connection, cursor = self.connection()
        cursor.fetchall.return_value = [
            (
                self.task_id,
                "Prepare client report",
                "Include the September data.",
                "completed",
                date(2026, 10, 3),
                ENDED_AT,
                "owner",
                "member",
                None,
                None,
                None,
                None,
                901,
                4,
                STARTED_AT,
                ENDED_AT,
                "premium",
                1,
                4800,
            )
        ]
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=project,
        ):
            response = self.client.get(f"/projects/{self.project_id}/task-work")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Prepare client report", response.data)
        self.assertIn(b"View time entry #901", response.data)
        self.assertIn(b'href="/projects/8#time-entry-901"', response.data)


    def test_overdue_badge_appears_on_unified_task_page(self):
        project = self.log_in()
        connection, cursor = self.connection()
        cursor.fetchall.return_value = [
            (
                self.task_id,
                "Prepare client report",
                "Include the September data.",
                "pending",
                date(2026, 10, 3),
                None,
                "owner",
                "member",
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                "premium",
                0,
                0,
            )
        ]
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=project,
        ), patch(
            "momentum.routes.task_work_sessions.datetime"
        ) as mocked_datetime:
            mocked_datetime.now.return_value.date.return_value = date(2026, 10, 5)
            response = self.client.get(f"/projects/{self.project_id}/task-work")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Overdue", response.data)
        self.assertIn(b"Due 03 Oct 2026", response.data)
        self.assertIn(b"Start task", response.data)

    def test_free_account_sees_creation_upgrade_empty_state(self):
        project = self.log_in()
        with self.client.session_transaction() as browser_session:
            browser_session["subscription_status"] = "free"
        connection, cursor = self.connection()
        cursor.fetchall.return_value = []
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=project,
        ):
            response = self.client.get(f"/projects/{self.project_id}/task-work")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Task work is locked", response.data)
        self.assertIn(b"Free accounts cannot use Task work", response.data)
        self.assertIn(b"View Trial and Premium plans", response.data)

    def test_free_collaborator_cannot_start_task_created_by_premium_member(self):
        project = self.log_in()
        with self.client.session_transaction() as browser_session:
            browser_session["subscription_status"] = "free"
        connection, cursor = self.connection()
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=project,
        ), patch(
            "momentum.routes.task_work_sessions._task_for_update",
            return_value=self.task(tier="premium"),
        ), patch(
            "momentum.routes.task_work_sessions._open_sessions_for_start",
            return_value=[],
        ), patch(
            "momentum.routes.task_work_sessions.current_utc_time",
            return_value=STARTED_AT,
        ):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/{self.task_id}/start"
            )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            any("INSERT INTO todo_task_sessions" in call.args[0]
                for call in cursor.execute.call_args_list)
        )
        connection.commit.assert_not_called()
        connection.rollback.assert_called_once()

    def test_start_uses_acting_member_and_timezone_aware_timestamp(self):
        project = self.log_in()
        connection, cursor = self.connection()
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=project,
        ), patch(
            "momentum.routes.task_work_sessions._task_for_update",
            return_value=self.task(),
        ), patch(
            "momentum.routes.task_work_sessions._open_sessions_for_start",
            return_value=[],
        ), patch(
            "momentum.routes.task_work_sessions.current_utc_time",
            return_value=STARTED_AT,
        ):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/{self.task_id}/start"
            )

        self.assertEqual(response.status_code, 302)
        self.assertIsNotNone(STARTED_AT.tzinfo)
        queries = [call.args for call in cursor.execute.call_args_list]
        insert = next(item for item in queries if "INSERT INTO todo_task_sessions" in item[0])
        self.assertEqual(insert[1], (self.task_id, 4, STARTED_AT))
        self.assertTrue(any("SET status = 'in_progress'" in item[0] for item in queries))
        connection.commit.assert_called_once()

    def test_second_open_session_is_not_created(self):
        project = self.log_in()
        connection, cursor = self.connection()
        existing = {
            "session_id": 14,
            "task_id": self.task_id,
            "user_id": 4,
            "started_at": STARTED_AT,
        }
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=project,
        ), patch(
            "momentum.routes.task_work_sessions._task_for_update",
            return_value=self.task(status="in_progress"),
        ), patch(
            "momentum.routes.task_work_sessions._open_sessions_for_start",
            return_value=[existing],
        ):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/{self.task_id}/start"
            )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            any(
                "INSERT INTO todo_task_sessions" in call.args[0]
                for call in cursor.execute.call_args_list
            )
        )
        connection.commit.assert_not_called()
        connection.rollback.assert_called_once()

    def test_complete_creates_normal_time_entry_and_finishes_atomically(self):
        project = self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (901,)
        active_session = {
            "session_id": 14,
            "task_id": self.task_id,
            "user_id": 4,
            "started_at": STARTED_AT,
        }
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=project,
        ), patch(
            "momentum.routes.task_work_sessions._task_for_update",
            return_value=self.task(status="in_progress"),
        ), patch(
            "momentum.routes.task_work_sessions._open_session_for_update",
            return_value=active_session,
        ), patch(
            "momentum.routes.task_work_sessions.current_utc_time",
            return_value=ENDED_AT,
        ), patch(
            "momentum.routes.task_work_sessions.has_overlapping_time_entry",
            return_value=False,
        ), patch(
            "momentum.routes.task_work_sessions.award_achievements",
            return_value=[],
        ):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/{self.task_id}/complete"
            )

        self.assertEqual(response.status_code, 302)
        calls = [call.args for call in cursor.execute.call_args_list]
        insert = next(item for item in calls if "INSERT INTO time_entries" in item[0])
        self.assertIn("todo_task_id", insert[0])
        self.assertEqual(
            insert[1],
            (
                self.project_id,
                4,
                STARTED_AT,
                ENDED_AT,
                "Prepare client report",
                "Include the September data.",
                self.task_id,
            ),
        )
        self.assertTrue(any("UPDATE todo_task_sessions" in item[0] for item in calls))
        self.assertTrue(any("SET status = 'completed'" in item[0] for item in calls))
        connection.commit.assert_called_once()

    def test_overlap_keeps_task_in_progress_and_creates_nothing(self):
        project = self.log_in()
        connection, cursor = self.connection()
        active_session = {
            "session_id": 14,
            "task_id": self.task_id,
            "user_id": 4,
            "started_at": STARTED_AT,
        }
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=project,
        ), patch(
            "momentum.routes.task_work_sessions._task_for_update",
            return_value=self.task(status="in_progress"),
        ), patch(
            "momentum.routes.task_work_sessions._open_session_for_update",
            return_value=active_session,
        ), patch(
            "momentum.routes.task_work_sessions.current_utc_time",
            return_value=ENDED_AT,
        ), patch(
            "momentum.routes.task_work_sessions.has_overlapping_time_entry",
            return_value=True,
        ):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/{self.task_id}/complete"
            )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            any(
                "INSERT INTO time_entries" in call.args[0]
                for call in cursor.execute.call_args_list
            )
        )
        connection.commit.assert_not_called()
        connection.rollback.assert_called_once()

    def test_repeated_completion_does_not_create_duplicate_entry(self):
        project = self.log_in()
        connection, cursor = self.connection()
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=project,
        ), patch(
            "momentum.routes.task_work_sessions._task_for_update",
            return_value=self.task(status="completed"),
        ):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/{self.task_id}/complete"
            )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            any(
                "INSERT INTO time_entries" in call.args[0]
                for call in cursor.execute.call_args_list
            )
        )
        connection.commit.assert_not_called()
        connection.rollback.assert_called_once()

    def test_database_failure_rolls_back_all_completion_changes(self):
        project = self.log_in()
        connection, cursor = self.connection()
        cursor.execute.side_effect = psycopg2.DatabaseError("insert failed")
        active_session = {
            "session_id": 14,
            "task_id": self.task_id,
            "user_id": 4,
            "started_at": STARTED_AT,
        }
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=project,
        ), patch(
            "momentum.routes.task_work_sessions._task_for_update",
            return_value=self.task(status="in_progress"),
        ), patch(
            "momentum.routes.task_work_sessions._open_session_for_update",
            return_value=active_session,
        ), patch(
            "momentum.routes.task_work_sessions.current_utc_time",
            return_value=ENDED_AT,
        ), patch(
            "momentum.routes.task_work_sessions.has_overlapping_time_entry",
            return_value=False,
        ):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/{self.task_id}/complete"
            )

        self.assertEqual(response.status_code, 302)
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
