"""Acceptance tests for CMP2-29 project-role task permissions."""

import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from momentum import create_app


STARTED_AT = datetime(2026, 10, 1, 2, 0, tzinfo=timezone.utc)


class TaskRolePermissionTests(unittest.TestCase):
    project_id = 8
    task_id = 29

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
            browser_session["subscription_status"] = "free"

    def project(self, role="collaborator"):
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

    def task(self, tier="premium", status="pending"):
        return {
            "task_id": self.task_id,
            "project_id": self.project_id,
            "title": "Prepare report",
            "description": "Check all figures.",
            "status": status,
            "deleted_at": None,
            "creator_tier": tier,
        }

    @staticmethod
    def connection():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def test_viewer_sees_tasks_without_any_mutation_controls(self):
        connection, cursor = self.connection()
        cursor.fetchone.return_value = ("free",)
        cursor.fetchall.return_value = [
            (
                self.task_id,
                "Prepare report",
                "Check all figures.",
                "pending",
                None,
                None,
                "owner",
                None,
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
            return_value=self.project("viewer"),
        ):
            response = self.client.get(f"/projects/{self.project_id}/task-work")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Prepare report", response.data)
        for control in (b"Create task", b"Start task", b"Resume task", b">Pause<", b">Complete<"):
            self.assertNotIn(control, response.data)

    def test_every_timing_mutation_rechecks_viewer_role(self):
        paths = ("start", "pause", "resume", "complete")
        for action in paths:
            with self.subTest(action=action):
                connection, cursor = self.connection()
                with patch(
                    "momentum.routes.task_work_sessions.get_db",
                    return_value=connection,
                ), patch(
                    "momentum.routes.task_work_sessions._project_for_task",
                    return_value=self.project("viewer"),
                ):
                    response = self.client.post(
                        f"/projects/{self.project_id}/tasks/{self.task_id}/{action}"
                    )

                self.assertEqual(response.status_code, 403)
                self.assertFalse(cursor.execute.called)
                connection.commit.assert_not_called()

    def test_former_member_cannot_view_or_start_tasks(self):
        connection, cursor = self.connection()
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions.accessible_project",
            return_value=None,
        ) as access_check:
            view_response = self.client.get(
                f"/projects/{self.project_id}/task-work"
            )
            start_response = self.client.post(
                f"/projects/{self.project_id}/tasks/{self.task_id}/start"
            )

        self.assertEqual(view_response.status_code, 403)
        self.assertEqual(start_response.status_code, 403)
        self.assertEqual(access_check.call_count, 2)
        self.assertFalse(cursor.execute.called)

    def test_role_change_takes_effect_on_the_next_request(self):
        with self.client.session_transaction() as browser_session:
            browser_session["subscription_status"] = "premium"
        connection, cursor = self.connection()
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            side_effect=[self.project("collaborator"), self.project("viewer")],
        ) as project_check, patch(
            "momentum.routes.task_work_sessions._task_for_update",
            return_value=self.task(),
        ), patch(
            "momentum.routes.task_work_sessions._open_sessions_for_start",
            return_value=[],
        ), patch(
            "momentum.routes.task_work_sessions.current_utc_time",
            return_value=STARTED_AT,
        ):
            first = self.client.post(
                f"/projects/{self.project_id}/tasks/{self.task_id}/start"
            )
            second = self.client.post(
                f"/projects/{self.project_id}/tasks/{self.task_id}/start"
            )

        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 403)
        self.assertEqual(project_check.call_count, 2)
        inserts = [
            call for call in cursor.execute.call_args_list
            if "INSERT INTO todo_task_sessions" in call.args[0]
        ]
        self.assertEqual(len(inserts), 1)
        self.assertEqual(connection.commit.call_count, 1)

    def test_expired_creator_locks_task_for_owner_and_collaborator(self):
        for role in ("owner", "collaborator"):
            with self.subTest(role=role):
                connection, cursor = self.connection()
                with patch(
                    "momentum.routes.task_work_sessions.get_db",
                    return_value=connection,
                ), patch(
                    "momentum.routes.task_work_sessions._project_for_task",
                    return_value=self.project(role),
                ), patch(
                    "momentum.routes.task_work_sessions._task_for_update",
                    return_value=self.task(tier="free"),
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


if __name__ == "__main__":
    unittest.main()
