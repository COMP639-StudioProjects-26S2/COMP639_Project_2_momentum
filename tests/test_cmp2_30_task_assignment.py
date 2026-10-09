"""Acceptance tests for CMP2-30 task ownership and assignment."""

import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from momentum import create_app


class TaskAssignmentTests(unittest.TestCase):
    project_id = 8
    task_id = 30

    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        from unittest.mock import patch
        # Context processors retain the registered function, so inject template-only stubs.
        self.app.context_processor(lambda: {"metric_choices": lambda: [], "task_metric_target": lambda task_id: None, "metric_edit_allowed": lambda: True})
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 4
            browser_session["username"] = "creator"
            browser_session["timezone"] = "Pacific/Auckland"
            browser_session["subscription_status"] = "premium"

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

    def task(self, creator_id=4, assignee_id=None, tier="premium"):
        return {
            "task_id": self.task_id,
            "project_id": self.project_id,
            "created_by_user_id": creator_id,
            "assigned_to_user_id": assignee_id,
            "title": "Prepare report",
            "description": "Check all figures.",
            "due_date": date(2026, 10, 10),
            "status": "pending",
            "creator_tier": tier,
        }

    @staticmethod
    def connection():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def test_task_creator_is_recorded_by_existing_create_route(self):
        source = Path("momentum/routes/project_tasks.py").read_text(encoding="utf-8")
        self.assertIn("project_id, created_by_user_id, title", source)
        self.assertIn('session["user_id"]', source)

    def test_creator_can_edit_and_assignment_choices_exclude_viewers(self):
        connection, cursor = self.connection()
        cursor.fetchall.return_value = [
            (1, "project_owner", "owner"),
            (4, "creator", "collaborator"),
        ]
        with patch(
            "momentum.routes.project_tasks.get_db", return_value=connection
        ), patch(
            "momentum.routes.project_tasks._project_for_task",
            return_value=self.project("collaborator"),
        ), patch(
            "momentum.routes.project_tasks._task_for_management",
            return_value=self.task(),
        ):
            response = self.client.get(
                f"/projects/{self.project_id}/tasks/{self.task_id}/edit"
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"project_owner", response.data)
        self.assertIn(b"creator", response.data)
        self.assertNotIn(b"Viewer", response.data)
        member_query = next(
            call.args[0]
            for call in cursor.execute.call_args_list
            if "FROM project_members" in call.args[0]
        )
        self.assertIn("role IN ('owner', 'collaborator')", member_query)

    def test_project_owner_can_assign_another_creators_task(self):
        connection, cursor = self.connection()
        cursor.fetchall.return_value = [
            (1, "project_owner", "owner"),
            (6, "assignee", "collaborator"),
        ]
        with patch(
            "momentum.routes.project_tasks.get_db", return_value=connection
        ), patch(
            "momentum.routes.project_tasks._project_for_task",
            return_value=self.project("owner"),
        ), patch(
            "momentum.routes.project_tasks._task_for_management",
            return_value=self.task(creator_id=9),
        ):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/{self.task_id}/edit",
                data={
                    "title": "Updated report",
                    "description": "Check the final figures.",
                    "due_date": "2026-10-12",
                    "assigned_to_user_id": "6",
                },
            )

        self.assertEqual(response.status_code, 302)
        update = next(
            call.args
            for call in cursor.execute.call_args_list
            if "UPDATE todo_tasks" in call.args[0]
        )
        self.assertEqual(
            update[1],
            (
                "Updated report",
                "Check the final figures.",
                "2026-10-12",
                6,
                self.task_id,
                self.project_id,
            ),
        )
        connection.commit.assert_called_once()

    def test_viewer_non_creator_collaborator_and_non_member_cannot_modify(self):
        scenarios = (
            (self.project("viewer"), self.task(), 403),
            (self.project("collaborator"), self.task(creator_id=9), 403),
            (None, self.task(), 403),
        )
        for project, task, expected in scenarios:
            with self.subTest(project=project):
                connection, cursor = self.connection()
                project_patch = patch(
                    "momentum.routes.project_tasks._project_for_task",
                    return_value=project,
                )
                if project is None:
                    project_patch = patch(
                        "momentum.routes.project_tasks._project_for_task",
                        side_effect=lambda *_: __import__("flask").abort(403),
                    )
                with patch(
                    "momentum.routes.project_tasks.get_db", return_value=connection
                ), project_patch, patch(
                    "momentum.routes.project_tasks._task_for_management",
                    return_value=task,
                ):
                    edit_response = self.client.post(
                        f"/projects/{self.project_id}/tasks/{self.task_id}/edit",
                        data={"title": "Blocked"},
                    )
                    delete_response = self.client.post(
                        f"/projects/{self.project_id}/tasks/{self.task_id}/delete"
                    )

                self.assertEqual(edit_response.status_code, expected)
                self.assertEqual(delete_response.status_code, expected)
                self.assertFalse(
                    any("UPDATE todo_tasks" in call.args[0] for call in cursor.execute.call_args_list)
                )
                connection.commit.assert_not_called()

    def test_viewer_or_non_member_cannot_be_submitted_as_assignee(self):
        connection, cursor = self.connection()
        cursor.fetchall.return_value = [(1, "project_owner", "owner")]
        with patch(
            "momentum.routes.project_tasks.get_db", return_value=connection
        ), patch(
            "momentum.routes.project_tasks._project_for_task",
            return_value=self.project("collaborator"),
        ), patch(
            "momentum.routes.project_tasks._task_for_management",
            return_value=self.task(),
        ):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/{self.task_id}/edit",
                data={
                    "title": "Prepare report",
                    "description": "Check all figures.",
                    "due_date": "2026-10-10",
                    "assigned_to_user_id": "99",
                },
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"current project Owner or Collaborator", response.data)
        self.assertFalse(
            any("UPDATE todo_tasks" in call.args[0] for call in cursor.execute.call_args_list)
        )
        connection.commit.assert_not_called()

    def test_creator_or_project_owner_soft_deletes_task(self):
        for role, creator_id in (("collaborator", 4), ("owner", 9)):
            with self.subTest(role=role):
                connection, cursor = self.connection()
                with patch(
                    "momentum.routes.project_tasks.get_db", return_value=connection
                ), patch(
                    "momentum.routes.project_tasks._project_for_task",
                    return_value=self.project(role),
                ), patch(
                    "momentum.routes.project_tasks._task_for_management",
                    return_value=self.task(creator_id=creator_id),
                ):
                    response = self.client.post(
                        f"/projects/{self.project_id}/tasks/{self.task_id}/delete"
                    )

                self.assertEqual(response.status_code, 302)
                query = next(
                    call.args[0]
                    for call in cursor.execute.call_args_list
                    if "UPDATE todo_tasks" in call.args[0]
                )
                self.assertIn("SET deleted_at = CURRENT_TIMESTAMP", query)
                self.assertNotIn("DELETE FROM todo_tasks", query)
                connection.commit.assert_called_once()

    def test_assignment_is_visible_without_restricting_time_controls(self):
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
                "creator",
                "assignee",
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
                9,
                6,
            )
        ]
        with patch(
            "momentum.routes.task_work_sessions.get_db", return_value=connection
        ), patch(
            "momentum.routes.task_work_sessions._project_for_task",
            return_value=self.project("collaborator"),
        ):
            response = self.client.get(f"/projects/{self.project_id}/task-work")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Assignee", response.data)
        self.assertIn(b">assignee</strong>", response.data)
        self.assertIn(b"Primary responsibility; project roles stay the same", response.data)
        self.assertIn(b"Start task", response.data)
        self.assertNotIn(b"Edit &amp; assign", response.data)

    def test_database_clears_assignment_when_member_leaves_or_becomes_viewer(self):
        migration = Path("sql/005_todo_list.sql").read_text(encoding="utf-8")
        self.assertIn("CREATE OR REPLACE FUNCTION clear_invalid_todo_task_assignment", migration)
        self.assertIn("SET assigned_to_user_id = NULL", migration)
        self.assertIn("AFTER DELETE ON project_members", migration)
        self.assertIn("AFTER UPDATE ON project_members", migration)
        self.assertIn("NEW.role = 'viewer'", migration)


if __name__ == "__main__":
    unittest.main()
