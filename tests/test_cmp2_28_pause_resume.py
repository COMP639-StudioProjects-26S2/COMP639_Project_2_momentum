"""Acceptance tests for CMP2-28 task pause, resume, and cumulative time."""

import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import psycopg2

from momentum import create_app


STARTED_AT = datetime(2026, 9, 30, 1, 0, tzinfo=timezone.utc)
ENDED_AT = STARTED_AT + timedelta(minutes=45)


class PauseResumeTaskTests(unittest.TestCase):
    project_id = 8
    task_id = 28

    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        from unittest.mock import patch
        # Context processors retain the registered function, so inject template-only stubs.
        self.app.context_processor(lambda: {"metric_choices": lambda: [], "task_metric_target": lambda task_id: None, "metric_edit_allowed": lambda: True})
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 4
            browser_session["username"] = "member"
            browser_session["timezone"] = "Pacific/Auckland"
            browser_session["subscription_status"] = "premium"

    @staticmethod
    def connection():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def project(self):
        return {
            "project_id": self.project_id,
            "name": "Alpha",
            "current_user_role": "collaborator",
            "description": "Project",
            "cover_image_path": None,
            "created_at": None,
            "archived_at": None,
            "is_archived": False,
        }

    def task(self, status="in_progress"):
        return {
            "task_id": self.task_id,
            "project_id": self.project_id,
            "title": "Prepare client report",
            "description": "Include the September data.",
            "status": status,
            "deleted_at": None,
            "creator_tier": "premium",
        }

    def active_session(self):
        return {
            "session_id": 21,
            "task_id": self.task_id,
            "user_id": 4,
            "started_at": STARTED_AT,
        }

    def test_paused_task_shows_cumulative_time_and_resume_action(self):
        connection, cursor = self.connection()
        cursor.fetchall.return_value = [
            (
                self.task_id,
                "Prepare client report",
                "Include the September data.",
                "in_progress",
                date(2026, 10, 7),
                None,
                "owner",
                "member",
                None,
                None,
                None,
                None,
                902,
                4,
                STARTED_AT,
                ENDED_AT,
                "premium",
                2,
                5400,
            )
        ]
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=self.project(),
        ):
            response = self.client.get(f"/projects/{self.project_id}/task-work")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"1h 30m", response.data)
        self.assertIn(b"2 recorded sessions", response.data)
        self.assertIn(b"Resume task", response.data)
        self.assertIn(b"/resume", response.data)

    def test_pause_records_member_session_and_keeps_task_in_progress(self):
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (902,)
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=self.project(),
        ), patch(
            "momentum.routes.task_work_sessions._task_for_update",
            return_value=self.task(),
        ), patch(
            "momentum.routes.task_work_sessions._open_session_for_update",
            return_value=self.active_session(),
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
                f"/projects/{self.project_id}/tasks/{self.task_id}/pause"
            )

        self.assertEqual(response.status_code, 302)
        calls = [call.args for call in cursor.execute.call_args_list]
        insert = next(item for item in calls if "INSERT INTO time_entries" in item[0])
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
        self.assertFalse(any("status = 'completed'" in item[0] for item in calls))
        connection.commit.assert_called_once()

    def test_resume_starts_another_session_for_the_same_task(self):
        connection, cursor = self.connection()
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=self.project(),
        ), patch(
            "momentum.routes.task_work_sessions._task_for_update",
            return_value=self.task(),
        ), patch(
            "momentum.routes.task_work_sessions._task_has_recorded_session",
            return_value=True,
        ), patch(
            "momentum.routes.task_work_sessions._open_sessions_for_start",
            return_value=[],
        ), patch(
            "momentum.routes.task_work_sessions.current_utc_time",
            return_value=ENDED_AT,
        ):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/{self.task_id}/resume"
            )

        self.assertEqual(response.status_code, 302)
        calls = [call.args for call in cursor.execute.call_args_list]
        insert = next(item for item in calls if "INSERT INTO todo_task_sessions" in item[0])
        self.assertEqual(insert[1], (self.task_id, 4, ENDED_AT))
        connection.commit.assert_called_once()

    def test_resume_without_recorded_session_is_rejected(self):
        connection, cursor = self.connection()
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=self.project(),
        ), patch(
            "momentum.routes.task_work_sessions._task_for_update",
            return_value=self.task(),
        ), patch(
            "momentum.routes.task_work_sessions._task_has_recorded_session",
            return_value=False,
        ):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/{self.task_id}/resume"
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

    def test_pause_overlap_rolls_back_without_entry_or_state_change(self):
        connection, cursor = self.connection()
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=self.project(),
        ), patch(
            "momentum.routes.task_work_sessions._task_for_update",
            return_value=self.task(),
        ), patch(
            "momentum.routes.task_work_sessions._open_session_for_update",
            return_value=self.active_session(),
        ), patch(
            "momentum.routes.task_work_sessions.current_utc_time",
            return_value=ENDED_AT,
        ), patch(
            "momentum.routes.task_work_sessions.has_overlapping_time_entry",
            return_value=True,
        ):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/{self.task_id}/pause"
            )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            any(
                "INSERT INTO time_entries" in call.args[0]
                or "UPDATE todo_task_sessions" in call.args[0]
                for call in cursor.execute.call_args_list
            )
        )
        connection.commit.assert_not_called()
        connection.rollback.assert_called_once()

    def test_pause_database_failure_rolls_back_the_whole_action(self):
        connection, cursor = self.connection()
        cursor.execute.side_effect = psycopg2.DatabaseError("insert failed")
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=self.project(),
        ), patch(
            "momentum.routes.task_work_sessions._task_for_update",
            return_value=self.task(),
        ), patch(
            "momentum.routes.task_work_sessions._open_session_for_update",
            return_value=self.active_session(),
        ), patch(
            "momentum.routes.task_work_sessions.current_utc_time",
            return_value=ENDED_AT,
        ), patch(
            "momentum.routes.task_work_sessions.has_overlapping_time_entry",
            return_value=False,
        ):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/{self.task_id}/pause"
            )

        self.assertEqual(response.status_code, 302)
        connection.commit.assert_not_called()
        connection.rollback.assert_called_once()

    def test_complete_without_open_session_creates_no_entry(self):
        connection, cursor = self.connection()
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=self.project(),
        ), patch(
            "momentum.routes.task_work_sessions._task_for_update",
            return_value=self.task(),
        ), patch(
            "momentum.routes.task_work_sessions._open_session_for_update",
            return_value=None,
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


if __name__ == "__main__":
    unittest.main()
