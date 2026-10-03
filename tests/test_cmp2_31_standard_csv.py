"""CMP2-31: standard CSVs export recorded work, not planning records."""

import csv
import io
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import psycopg2
from momentum import create_app


class StandardCSVTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 4
            session["username"] = "member"
        self.start = datetime(2026, 10, 1, 9, tzinfo=ZoneInfo("Pacific/Auckland"))
        self.end = self.start + timedelta(hours=1)
        self.form = {
            "start_timestamp": "2026-10-01T00:00",
            "end_timestamp": "2026-10-02T00:00",
            "action": "download",
        }
        self.project = {
            "project_id": 8, "name": "Alpha", "is_archived": False,
            "current_user_role": "owner",
        }

    def export(self, personal, rows, *, allowed=True, limit_error=False):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = rows
        if personal:
            with patch("momentum.routes.timesheet_export.get_db", return_value=connection):
                response = self.client.post("/timesheet/export", data=self.form)
        else:
            with patch("momentum.routes.projects.get_db", return_value=connection), patch(
                "momentum.routes.projects.accessible_project",
                return_value=self.project if allowed else None,
            ), patch(
                "momentum.routes.projects.assert_export_allowed",
                side_effect=psycopg2.Error("Free export limit exceeded") if limit_error else None,
            ) as limits:
                response = self.client.post("/projects/8/export", data=self.form)
            if allowed:
                limits.assert_called_once()
        return response, cursor

    def test_both_csv_queries_use_only_time_entries_and_keep_existing_columns(self):
        for personal in (True, False):
            with self.subTest(personal=personal):
                row = (self.start, self.end, "Alpha" if personal else "member", "Recorded task session", "Work")
                response, cursor = self.export(personal, [row])
                self.assertEqual(response.status_code, 200)
                table = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
                expected = ["Start Timestamp", "End Timestamp", "Project Name"]
                if not personal:
                    expected.append("User")
                expected += ["Activity", "Description", "Duration"]
                self.assertEqual(table[0], expected)
                self.assertEqual(table[1][0:3], ["2026-10-01 09:00:00", "2026-10-01 10:00:00", "Alpha"])
                self.assertEqual(table[1][-3:], ["Recorded task session", "Work", "1.00"])
                query = next(c.args[0].lower() for c in cursor.execute.call_args_list if "from time_entries" in c.args[0].lower())
                self.assertNotIn("todo_tasks", query)
                self.assertNotIn("todo_task_sessions", query)
                self.assertNotIn("status", query)
                if personal:
                    self.assertIn("te.user_id = %s", query)
                    self.assertIn("pm.role IN ('owner', 'collaborator')".lower(), query)

    def test_planning_only_project_produces_headers_only(self):
        # The DB returns no time_entries even if there are pending/open tasks.
        for personal in (True, False):
            with self.subTest(personal=personal):
                response, _ = self.export(personal, [])
                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(list(csv.reader(io.StringIO(response.get_data(as_text=True))))), 1)

    def test_manual_and_task_session_work_share_one_unchanged_format(self):
        for personal in (True, False):
            with self.subTest(personal=personal):
                identity = "Alpha" if personal else "member"
                rows = [(self.start, self.end, identity, activity, 'Notes, with "quotes"') for activity in ("Manual work", "Paused task session", "Completed task session")]
                response, _ = self.export(personal, rows)
                table = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
                self.assertEqual(len(table), 4)
                self.assertTrue(all(row[-1] == "1.00" for row in table[1:]))
                self.assertTrue(all(row[-2] == 'Notes, with "quotes"' for row in table[1:]))

    def test_project_export_preserves_membership_and_free_limit_rejection(self):
        response, cursor = self.export(False, [], allowed=False)
        self.assertEqual(response.status_code, 403)
        cursor.fetchall.assert_not_called()
        response, cursor = self.export(False, [], limit_error=True)
        self.assertEqual(response.status_code, 400)
        cursor.fetchall.assert_not_called()

    def test_login_and_date_validation_still_apply(self):
        with self.client.session_transaction() as session:
            session.clear()
        for path in ("/timesheet/export", "/projects/8/export"):
            self.assertEqual(self.client.post(path, data=self.form).status_code, 302)


if __name__ == "__main__":
    unittest.main()
