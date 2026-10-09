"""CMP2-32: expiry preserves tasks and recorded work, but locks actions."""

import unittest
from unittest.mock import MagicMock, patch
from contextlib import ExitStack

from momentum import create_app


class TaskExpiryTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        from unittest.mock import patch
        # Context processors retain the registered function, so inject template-only stubs.
        self.app.context_processor(lambda: {"metric_choices": lambda: [], "task_metric_target": lambda task_id: None, "metric_edit_allowed": lambda: True})
        with self.client.session_transaction() as session:
            session["user_id"] = 4
            session["username"] = "creator"
            session["subscription_status"] = "premium"  # Deliberately stale.
            session["timezone"] = "Pacific/Auckland"

    def project(self, role="collaborator", archived=False):
        return {"project_id": 8, "name": "Alpha", "current_user_role": role, "is_archived": archived}

    def task(self, creator=4, tier="free"):
        return {
            "task_id": 32, "project_id": 8, "created_by_user_id": creator,
            "assigned_to_user_id": None, "title": "Preserved planning record",
            "description": "Keep these notes", "due_date": None,
            "status": "in_progress", "deleted_at": None, "creator_tier": tier,
        }

    def connections(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = ("free",)
        return connection, cursor

    def test_locked_tasks_remain_visible_for_all_current_roles(self):
        for role in ("owner", "collaborator", "viewer"):
            with self.subTest(role=role):
                connection, cursor = self.connections()
                cursor.fetchall.return_value = [(32, "Preserved planning record", "Keep these notes", "in_progress", None, None, "creator", None, None, None, None, None, 901, 4, None, None, "free", 1, 3600, 4, None)]
                with patch("momentum.routes.task_work_sessions.get_db", return_value=connection), patch("momentum.routes.task_work_sessions._project_for_task", return_value=self.project(role)):
                    response = self.client.get("/projects/8/task-work")
                self.assertEqual(response.status_code, 200)
                self.assertIn(b"Preserved planning record", response.data)
                self.assertIn(b"Task locked", response.data)
                self.assertIn(b"View time entry #901", response.data)
                self.assertNotIn(b">Create task</a>", response.data)
                self.assertNotIn(b'/tasks/32/edit"', response.data)
                self.assertNotIn(b'/tasks/32/resume"', response.data)
                self.assertIn(b"disabled>Complete", response.data)
                self.assertIn(b'/tasks/32/delete"', response.data)

    def test_expired_creator_cannot_create_even_with_stale_premium_session(self):
        connection, cursor = self.connections()
        with patch("momentum.routes.project_tasks.get_db", return_value=connection), patch("momentum.routes.project_tasks._project_for_task", return_value=self.project()):
            response = self.client.post("/projects/8/tasks/new", data={"title": "New", "description": "Blocked"})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(any("INSERT" in c.args[0] for c in cursor.execute.call_args_list))
        connection.commit.assert_not_called()

    def test_locked_edit_get_and_post_are_rejected_before_loading_edit_form(self):
        for role, creator in (("collaborator", 4), ("owner", 9)):
            for method in ("get", "post"):
                with self.subTest(role=role, method=method):
                    connection, cursor = self.connections()
                    with patch("momentum.routes.project_tasks.get_db", return_value=connection), patch("momentum.routes.project_tasks._project_for_task", return_value=self.project(role)), patch("momentum.routes.project_tasks._task_for_management", return_value=self.task(creator)), patch("momentum.routes.project_tasks._assignable_members") as members:
                        response = getattr(self.client, method)("/projects/8/tasks/32/edit", data={"title": "Tampered"})
                    self.assertEqual(response.status_code, 302)
                    members.assert_not_called()
                    cursor.execute.assert_not_called()
                    connection.commit.assert_not_called()

    def test_all_timing_posts_reject_locked_creator_for_owner_and_collaborator(self):
        for role in ("owner", "collaborator"):
            for action in ("start", "pause", "resume", "complete"):
                with self.subTest(role=role, action=action):
                    connection, cursor = self.connections()
                    with patch("momentum.routes.task_work_sessions.get_db", return_value=connection), patch("momentum.routes.task_work_sessions._project_for_task", return_value=self.project(role)), patch("momentum.routes.task_work_sessions._task_for_update", return_value=self.task()), patch("momentum.routes.task_work_sessions._close_current_session") as close:
                        response = self.client.post(f"/projects/8/tasks/32/{action}")
                    self.assertEqual(response.status_code, 302)
                    close.assert_not_called()
                    cursor.execute.assert_not_called()
                    connection.commit.assert_not_called()

    def test_current_creator_and_owner_can_soft_delete_without_touching_entries(self):
        for role, creator, archived in (("collaborator", 4, False), ("viewer", 4, False), ("owner", 9, False), ("owner", 9, True)):
            with self.subTest(role=role, archived=archived):
                connection, cursor = self.connections()
                with patch("momentum.routes.project_tasks.get_db", return_value=connection), patch("momentum.routes.project_tasks._project_for_task", return_value=self.project(role, archived)), patch("momentum.routes.project_tasks._task_for_management", return_value=self.task(creator)):
                    response = self.client.post("/projects/8/tasks/32/delete")
                self.assertEqual(response.status_code, 302)
                self.assertEqual(cursor.execute.call_count, 1)
                query = cursor.execute.call_args.args[0]
                self.assertIn("SET deleted_at = CURRENT_TIMESTAMP", query)
                self.assertNotIn("time_entries", query)
                connection.commit.assert_called_once()

    def test_other_members_cannot_delete_locked_task(self):
        for role in ("collaborator", "viewer"):
            connection, cursor = self.connections()
            with patch("momentum.routes.project_tasks.get_db", return_value=connection), patch("momentum.routes.project_tasks._project_for_task", return_value=self.project(role)), patch("momentum.routes.project_tasks._task_for_management", return_value=self.task(creator=9)):
                response = self.client.post("/projects/8/tasks/32/delete")
            self.assertEqual(response.status_code, 403)
            cursor.execute.assert_not_called()

    def test_former_members_cannot_view_edit_delete_or_time_tasks(self):
        connection, cursor = self.connections()
        with ExitStack() as stack:
            for module in ("project_tasks", "task_work_sessions"):
                stack.enter_context(patch(f"momentum.routes.{module}.get_db", return_value=connection))
                stack.enter_context(patch(f"momentum.routes.{module}.accessible_project", return_value=None))
            for path in ("/projects/8/tasks", "/projects/8/task-work", "/projects/8/tasks/32/edit"):
                self.assertEqual(self.client.get(path).status_code, 403)
            for action in ("delete", "edit", "start", "pause", "resume", "complete"):
                self.assertEqual(self.client.post(f"/projects/8/tasks/32/{action}").status_code, 403)
        cursor.execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
