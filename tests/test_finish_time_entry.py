"""Focused SCRUM-55 tests for quick-updating the latest eligible entry."""

import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from momentum import create_app
from momentum.repositories.time_entries import most_recent_eligible_entry
from momentum.routes.time_entries import entry_is_active

NZ_TIME_ZONE = ZoneInfo("Pacific/Auckland")


class FinishTimeEntryTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()

    def sign_in(self, user_id=7):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id

    def test_only_an_entry_containing_now_is_active(self):
        now = datetime(2026, 8, 25, 10, 0, tzinfo=NZ_TIME_ZONE)
        self.assertTrue(
            entry_is_active(
                datetime(2026, 8, 25, 9, 0, tzinfo=NZ_TIME_ZONE),
                datetime(2026, 8, 25, 11, 0, tzinfo=NZ_TIME_ZONE),
                now,
            )
        )
        self.assertFalse(
            entry_is_active(
                datetime(2026, 8, 25, 8, 0, tzinfo=NZ_TIME_ZONE),
                datetime(2026, 8, 25, 9, 0, tzinfo=NZ_TIME_ZONE),
                now,
            )
        )

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.post("/time-entries/12/finish")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"], "/login?next=/time-entries/12/finish"
        )

    def test_get_cannot_finish_an_entry(self):
        self.sign_in()
        response = self.client.get("/time-entries/12/finish")
        self.assertEqual(response.status_code, 405)

    def test_most_recent_finished_entry_uses_prefilled_quick_update_modal(self):
        self.sign_in()
        now = datetime.now(NZ_TIME_ZONE)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = [
            [(22, "Course planning")],
            [
                (
                    12,
                    22,
                    "Course planning",
                    now - timedelta(hours=1),
                    now - timedelta(minutes=30),
                    "Planning",
                    "Initial notes",
                )
            ],
        ]

        with patch("momentum.routes.time_entries.get_db", return_value=connection):
            response = self.client.get("/timeline")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'data-bs-target="#quick-update-entry-12"', response.data)
        self.assertIn(b"Quick update time entry?", response.data)
        self.assertIn(b'value="Planning"', response.data)
        self.assertIn(b"Initial notes", response.data)
        self.assertIn(b"Confirm quick update", response.data)
        self.assertIn(b"Start date and time", response.data)
        self.assertIn(b"Current end time", response.data)
        self.assertIn(b"New end date and time", response.data)
        self.assertIn(
            (now - timedelta(hours=1)).strftime("%d %b %Y, %H:%M").encode(),
            response.data,
        )

    def test_author_can_update_most_recent_finished_entry(self):
        self.sign_in()
        connection = MagicMock()
        finished_at = datetime(2026, 8, 25, 10, 0, tzinfo=NZ_TIME_ZONE)
        selected_entry = (
            12,
            22,
            "Course planning",
            finished_at - timedelta(hours=1),
            finished_at - timedelta(minutes=30),
            "Planning",
            "Initial notes",
        )

        with (
            patch("momentum.routes.time_entries.get_db", return_value=connection),
            patch("momentum.routes.time_entries.datetime") as mocked_datetime,
            patch(
                "momentum.routes.time_entries.most_recent_eligible_entry",
                return_value=selected_entry,
            ),
            patch(
                "momentum.routes.time_entries.has_overlapping_time_entry",
                return_value=False,
            ) as overlap_check,
        ):
            mocked_datetime.now.return_value = finished_at
            response = self.client.post(
                "/time-entries/12/finish",
                data={"activity": "Updated activity", "description": "Final notes"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/timeline")
        cursor = connection.cursor.return_value.__enter__.return_value
        query, parameters = cursor.execute.call_args.args
        self.assertIn("UPDATE time_entries", query)
        self.assertEqual(
            parameters,
            (finished_at, "Updated activity", "Final notes", 12, 7),
        )
        overlap_check.assert_called_once_with(
            connection,
            user_id=7,
            start_timestamp=selected_entry[3],
            end_timestamp=finished_at,
            exclude_entry_id=12,
        )
        connection.commit.assert_called_once()

    def test_blank_activity_is_rejected_before_database_access(self):
        self.sign_in()
        with patch("momentum.routes.time_entries.get_db") as get_db:
            response = self.client.post(
                "/time-entries/12/finish",
                data={"activity": "   ", "description": "Notes"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/timeline")
        get_db.assert_not_called()

    def test_custom_end_is_saved_and_returns_to_project(self):
        self.sign_in()
        connection = MagicMock()
        start = datetime(2026, 8, 25, 9, 0, tzinfo=NZ_TIME_ZONE)
        selected = (
            12,
            22,
            "Course planning",
            start,
            start + timedelta(hours=1),
            "Planning",
            None,
        )
        with (
            patch("momentum.routes.time_entries.get_db", return_value=connection),
            patch(
                "momentum.routes.time_entries.most_recent_eligible_entry",
                return_value=selected,
            ),
            patch(
                "momentum.routes.time_entries.has_overlapping_time_entry",
                return_value=False,
            ) as overlap,
        ):
            response = self.client.post(
                "/time-entries/12/finish",
                data={
                    "activity": "Updated",
                    "end_timestamp": "2026-08-25T11:15:00",
                    "next": "/projects/22",
                },
            )
        end = start.replace(hour=11, minute=15)
        self.assertEqual(response.headers["Location"], "/projects/22")
        cursor = connection.cursor.return_value.__enter__.return_value
        self.assertEqual(
            cursor.execute.call_args.args[1], (end, "Updated", None, 12, 7)
        )
        self.assertEqual(overlap.call_args.kwargs["end_timestamp"], end)
        connection.commit.assert_called_once()

    def test_invalid_custom_end_does_not_save(self):
        self.sign_in()
        start = datetime(2026, 8, 25, 9, 0, tzinfo=NZ_TIME_ZONE)
        selected = (
            12,
            22,
            "Course planning",
            start,
            start + timedelta(hours=1),
            "Planning",
            None,
        )
        for end in ("", "invalid", "2026-08-25T08:59", "2026-08-25T09:00"):
            with self.subTest(end=end):
                connection = MagicMock()
                with (
                    patch(
                        "momentum.routes.time_entries.get_db", return_value=connection
                    ),
                    patch(
                        "momentum.routes.time_entries.most_recent_eligible_entry",
                        return_value=selected,
                    ),
                    patch(
                        "momentum.routes.time_entries.has_overlapping_time_entry"
                    ) as overlap,
                ):
                    response = self.client.post(
                        "/time-entries/12/finish",
                        data={
                            "activity": "Planning",
                            "end_timestamp": end,
                            "next": "/projects/22",
                        },
                    )
                self.assertEqual(response.headers["Location"], "/projects/22")
                connection.commit.assert_not_called()
                overlap.assert_not_called()

    def test_no_eligible_entry_shows_message_without_changing_a_record(self):
        self.sign_in()
        connection = MagicMock()

        with (
            patch("momentum.routes.time_entries.get_db", return_value=connection),
            patch(
                "momentum.routes.time_entries.most_recent_eligible_entry",
                return_value=None,
            ),
        ):
            response = self.client.post(
                "/time-entries/12/finish",
                data={"activity": "Planning", "description": ""},
                follow_redirects=True,
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"no eligible time entry", response.data)
        connection.commit.assert_not_called()

    def test_update_is_rejected_when_it_would_overlap_another_entry(self):
        self.sign_in()
        connection = MagicMock()
        now = datetime(2026, 8, 25, 10, 0, tzinfo=NZ_TIME_ZONE)
        selected_entry = (
            12,
            22,
            "Course planning",
            now - timedelta(hours=1),
            now - timedelta(minutes=30),
            "Planning",
            None,
        )

        with (
            patch("momentum.routes.time_entries.get_db", return_value=connection),
            patch("momentum.routes.time_entries.datetime") as mocked_datetime,
            patch(
                "momentum.routes.time_entries.most_recent_eligible_entry",
                return_value=selected_entry,
            ),
            patch(
                "momentum.routes.time_entries.has_overlapping_time_entry",
                return_value=True,
            ),
        ):
            mocked_datetime.now.return_value = now
            response = self.client.post(
                "/time-entries/12/finish",
                data={"activity": "Planning", "description": ""},
                follow_redirects=True,
            )

        self.assertIn(b"overlap another time entry", response.data)
        connection.commit.assert_not_called()

    def test_entry_other_than_latest_eligible_entry_is_rejected(self):
        self.sign_in()
        connection = MagicMock()
        now = datetime(2026, 8, 25, 10, 0, tzinfo=NZ_TIME_ZONE)
        selected_entry = (
            13,
            22,
            "Course planning",
            now - timedelta(minutes=20),
            now - timedelta(minutes=5),
            "Review",
            None,
        )

        with (
            patch("momentum.routes.time_entries.get_db", return_value=connection),
            patch("momentum.routes.time_entries.datetime") as mocked_datetime,
            patch(
                "momentum.routes.time_entries.most_recent_eligible_entry",
                return_value=selected_entry,
            ),
            patch(
                "momentum.routes.time_entries.has_overlapping_time_entry"
            ) as overlap_check,
        ):
            mocked_datetime.now.return_value = now
            response = self.client.post(
                "/time-entries/12/finish",
                data={"activity": "Planning", "description": ""},
                follow_redirects=True,
            )

        self.assertIn(b"most recent eligible time entry", response.data)
        overlap_check.assert_not_called()
        connection.commit.assert_not_called()

    def test_latest_eligible_entry_query_orders_by_start_then_id(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (12,)
        now = datetime(2026, 8, 25, 10, 0, tzinfo=NZ_TIME_ZONE)

        self.assertEqual(most_recent_eligible_entry(connection, 7, now), (12,))
        query, parameters = cursor.execute.call_args.args
        self.assertIn("pm.role IN ('owner', 'collaborator')", query)
        self.assertIn("te.start_timestamp < %s", query)
        self.assertIn("ORDER BY te.start_timestamp DESC, te.time_entry_id DESC", query)
        self.assertIn("LIMIT 1", query)
        self.assertEqual(parameters, (7, now))


if __name__ == "__main__":
    unittest.main()
