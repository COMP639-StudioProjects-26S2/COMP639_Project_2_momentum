"""SCRUM-53 tests for editing an existing time entry."""

import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from momentum import create_app


class EditTimeEntryTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 7
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        nz = ZoneInfo("Pacific/Auckland")
        self.entry = (
            12, 22, "Shared project",
            datetime(2026, 8, 14, 9, 0, tzinfo=nz),
            datetime(2026, 8, 14, 10, 0, tzinfo=nz),
            "Planning", "Original notes",
        )
        self.form = {
            "entry_date": "2026-08-14", "end_date": "2026-08-14",
            "start_time": "10:00", "end_time": "11:00",
            "activity": "Updated planning", "description": "Updated notes",
        }

    def test_get_prefills_the_authors_entry(self):
        self.cursor.fetchone.return_value = self.entry
        with patch("momentum.routes.time_entries.get_db", return_value=self.connection):
            response = self.client.get("/time-entries/12/edit")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'value="Planning"', response.data)
        self.assertIn(b"Original notes", response.data)

    def test_other_users_entry_is_hidden(self):
        self.cursor.fetchone.return_value = None
        with patch("momentum.routes.time_entries.get_db", return_value=self.connection):
            response = self.client.get("/time-entries/12/edit")
        self.assertEqual(response.status_code, 404)

    def test_valid_update_excludes_itself_from_overlap_check(self):
        self.cursor.fetchone.return_value = self.entry
        with patch("momentum.routes.time_entries.get_db", return_value=self.connection), patch(
            "momentum.routes.time_entries.has_overlapping_time_entry", return_value=False
        ) as overlap:
            response = self.client.post("/time-entries/12/edit", data=self.form)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/projects/22")
        overlap.assert_called_once()
        self.assertEqual(overlap.call_args.kwargs["exclude_entry_id"], 12)
        query, values = self.cursor.execute.call_args.args
        self.assertIn("UPDATE time_entries", query)
        self.assertEqual(values[-2:], (12, 7))
        self.connection.commit.assert_called_once()

    def test_conflicting_update_is_not_saved(self):
        self.cursor.fetchone.return_value = self.entry
        with patch("momentum.routes.time_entries.get_db", return_value=self.connection), patch(
            "momentum.routes.time_entries.has_overlapping_time_entry", return_value=True
        ):
            response = self.client.post("/time-entries/12/edit", data=self.form)
        self.assertEqual(response.status_code, 409)
        self.assertIn(b"conflicts with an existing entry", response.data)
        self.connection.commit.assert_not_called()

    def test_calendar_return_path_is_kept_for_cancel_and_save(self):
        self.cursor.fetchone.return_value = self.entry
        calendar_url = "/calendar?week=2026-08-17&projects=22"
        with patch("momentum.routes.time_entries.get_db", return_value=self.connection):
            get_response = self.client.get(
                "/time-entries/12/edit",
                query_string={"next": calendar_url},
            )
        self.assertIn(b'href="/calendar?week=2026-08-17&amp;projects=22"', get_response.data)

        self.cursor.fetchone.return_value = self.entry
        with patch("momentum.routes.time_entries.get_db", return_value=self.connection), patch(
            "momentum.routes.time_entries.has_overlapping_time_entry", return_value=False
        ):
            post_response = self.client.post(
                "/time-entries/12/edit",
                data=self.form | {"next": calendar_url},
            )
        self.assertEqual(post_response.headers["Location"], calendar_url)

    def test_external_return_path_is_rejected(self):
        self.cursor.fetchone.return_value = self.entry
        with patch("momentum.routes.time_entries.get_db", return_value=self.connection):
            response = self.client.get(
                "/time-entries/12/edit?next=https://example.com/steal"
            )
        self.assertNotIn(b"example.com", response.data)

    def test_calendar_can_reschedule_entry(self):
        self.cursor.fetchone.return_value = self.entry
        with patch("momentum.routes.time_entries.get_db", return_value=self.connection), patch(
            "momentum.routes.time_entries.has_overlapping_time_entry", return_value=False
        ):
            response = self.client.post(
                "/time-entries/12/reschedule",
                data={"start_timestamp": "2026-08-15T11:00", "end_timestamp": "2026-08-15T12:30"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"ok": True, "achievements": []})
        self.assertIn("UPDATE time_entries", self.cursor.execute.call_args.args[0])
        self.assertEqual(self.cursor.execute.call_args.args[1][-2:], (12, 7))
        self.connection.commit.assert_called_once()

    def test_calendar_reschedule_rejects_overlap(self):
        self.cursor.fetchone.return_value = self.entry
        with patch("momentum.routes.time_entries.get_db", return_value=self.connection), patch(
            "momentum.routes.time_entries.has_overlapping_time_entry", return_value=True
        ):
            response = self.client.post(
                "/time-entries/12/reschedule",
                data={"start_timestamp": "2026-08-15T11:00", "end_timestamp": "2026-08-15T12:30"},
            )
        self.assertEqual(response.status_code, 409)
        self.assertIn("overlap", response.json["error"])
        self.connection.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
