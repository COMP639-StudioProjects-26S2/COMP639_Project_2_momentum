"""Acceptance tests for CMP2-25: create a task inside an existing project."""

import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app


class CreateProjectTaskTests(unittest.TestCase):
    project_id = 8

    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        from unittest.mock import patch
        # Context processors retain the registered function, so inject template-only stubs.
        self.app.context_processor(lambda: {"metric_choices": lambda: [], "task_metric_target": lambda task_id: None, "metric_edit_allowed": lambda: True})

    def log_in(self, user_id=1):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "member"

    @staticmethod
    def connection(project_row):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = project_row
        cursor.fetchall.return_value = []
        return connection, cursor

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(f"/projects/{self.project_id}/tasks/new")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"],
            f"/login?next=/projects/{self.project_id}/tasks/new",
        )

    def test_owner_can_open_task_form(self):
        self.log_in()
        connection, _cursor = self.connection(
            (self.project_id, "Alpha", "owner", "Description", None, None, None)
        )
        _cursor.fetchone.side_effect = [
            (self.project_id, "Alpha", "owner", "Description", None, None, None),
            ("trial",),
        ]

        with patch("momentum.routes.project_tasks.get_db", return_value=connection):
            response = self.client.get(f"/projects/{self.project_id}/tasks/new")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Create a task", response.data)
        self.assertIn(b"Task title", response.data)

    def test_collaborator_can_create_task_with_description_and_due_date(self):
        self.log_in(user_id=4)
        connection, cursor = self.connection(
            (self.project_id, "Alpha", "collaborator", "Description", None, None, None)
        )
        cursor.fetchone.side_effect = [
            (self.project_id, "Alpha", "collaborator", "Description", None, None, None),
            ("trial",),
            (17,),
        ]

        with patch("momentum.routes.project_tasks.get_db", return_value=connection):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/new",
                data={
                    "title": "  Prepare   client report ",
                    "description": "  Include the September data. ",
                    "due_date": "2026-10-03",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"],
            f"/projects/{self.project_id}/task-work",
        )
        connection.commit.assert_called_once()
        insert_query, insert_values = cursor.execute.call_args.args
        self.assertIn("INSERT INTO todo_tasks", insert_query)
        self.assertEqual(
            insert_values,
            (self.project_id, 4, "Prepare client report", "Include the September data.", "2026-10-03"),
        )

    def test_viewer_cannot_create_a_task_even_by_posting_directly(self):
        self.log_in()
        connection, cursor = self.connection(
            (self.project_id, "Alpha", "viewer", "Description", None, None, None)
        )

        with patch("momentum.routes.project_tasks.get_db", return_value=connection):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/new", data={"title": "Blocked"}
            )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(any("INSERT INTO todo_tasks" in call.args[0] for call in cursor.execute.call_args_list))
        connection.commit.assert_not_called()

    def test_validation_keeps_values_and_rejects_bad_input(self):
        self.log_in()
        connection, _cursor = self.connection(
            (self.project_id, "Alpha", "owner", "Description", None, None, None)
        )
        _cursor.fetchone.side_effect = [
            (self.project_id, "Alpha", "owner", "Description", None, None, None),
            ("trial",),
        ]

        with patch("momentum.routes.project_tasks.get_db", return_value=connection):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/new",
                data={"title": "   ", "description": "Keep this", "due_date": "not-a-date"},
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Enter a task title.", response.data)
        self.assertIn(b"Enter a valid due date.", response.data)
        self.assertIn(b"Keep this", response.data)
        connection.commit.assert_not_called()

    def test_free_user_cannot_create_task_but_keeps_task_visibility(self):
        self.log_in()
        connection, cursor = self.connection(
            (self.project_id, "Alpha", "owner", "Description", None, None, None)
        )
        cursor.fetchone.side_effect = [
            (self.project_id, "Alpha", "owner", "Description", None, None, None),
            ("free",),
            (self.project_id, "Alpha", "owner", "Description", None, None, None),
            ("free",),
        ]

        with patch("momentum.routes.project_tasks.get_db", return_value=connection):
            response = self.client.post(
                f"/projects/{self.project_id}/tasks/new",
                data={"title": "Blocked task", "description": "No entitlement"},
                follow_redirects=True,
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Task work is available on Trial and Premium plans", response.data)
        self.assertIn(b"Creating tasks requires", response.data)
        self.assertIn(b"No tasks have been created", response.data)
        self.assertFalse(
            any("INSERT INTO todo_tasks" in call.args[0] for call in cursor.execute.call_args_list)
        )
        connection.commit.assert_not_called()

    def test_task_list_is_visible_to_a_current_viewer(self):
        self.log_in()
        connection, cursor = self.connection(
            (self.project_id, "Alpha", "viewer", "Description", None, None, None)
        )
        cursor.fetchone.side_effect = [
            (self.project_id, "Alpha", "viewer", "Description", None, None, None),
            ("trial",),
        ]
        cursor.fetchall.return_value = [
            (17, "Review draft", "Check the introduction", "pending", None, None)
        ]

        with patch("momentum.routes.project_tasks.get_db", return_value=connection):
            response = self.client.get(f"/projects/{self.project_id}/tasks")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Review draft", response.data)
        self.assertNotIn(b">Create task<", response.data)

    def test_free_member_can_view_tasks_but_cannot_create_one(self):
        self.log_in()
        connection, cursor = self.connection(
            (self.project_id, "Alpha", "owner", "Description", None, None, None)
        )
        cursor.fetchone.side_effect = [
            (self.project_id, "Alpha", "owner", "Description", None, None, None),
            ("free",),
        ]
        cursor.fetchall.return_value = [
            (17, "Review draft", "Check the introduction", "pending", None, None)
        ]

        with patch("momentum.routes.project_tasks.get_db", return_value=connection):
            response = self.client.get(f"/projects/{self.project_id}/tasks")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Review draft", response.data)
        self.assertIn(b"Creating tasks requires", response.data)
        self.assertNotIn(b">Create task<", response.data)


if __name__ == "__main__":
    unittest.main()
