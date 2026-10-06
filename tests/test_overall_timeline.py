import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from momentum import create_app


class OverallTimelineTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()

    def sign_in(self, user_id=7):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "timeline.user"

    def test_anonymous_user_is_sent_to_login(self):
        response = self.client.get("/timeline")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login?next=/timeline")

    def test_timeline_combines_own_eligible_entries_newest_first(self):
        self.sign_in()
        newest = datetime(2026, 8, 18, 10, 30, tzinfo=timezone.utc)
        oldest = newest - timedelta(days=2)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = [
            [(15, "Accessibility audit"), (22, "Course planning")],
            [
                (8, 22, "Course planning", newest, newest + timedelta(minutes=90), "Planning", "Prepared sprint goals."),
                (7, 15, "Accessibility audit", oldest, oldest + timedelta(hours=1), "Testing", None),
            ],
        ]

        with patch("momentum.routes.time_entries.get_db", return_value=connection):
            response = self.client.get("/timeline")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Course planning", response.data)
        self.assertIn(b"Accessibility audit", response.data)
        self.assertIn(b"1.50 hours", response.data)
        self.assertIn(b"Prepared sprint goals.", response.data)
        table_body = response.data.split(b"<tbody>", 1)[1]
        self.assertLess(table_body.index(b"Course planning"), table_body.index(b"Accessibility audit"))

        query, parameters = cursor.execute.call_args_list[-1].args
        self.assertIn("pm.role IN ('owner', 'collaborator')", query)
        self.assertIn("WHERE te.user_id = %s", query)
        self.assertIn("ORDER BY te.start_timestamp DESC", query)
        self.assertEqual(parameters, (7, 7))

    def test_timeline_filters_by_date_range_and_project(self):
        self.sign_in()
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = [[(22, "Course planning")], []]

        with patch("momentum.routes.time_entries.get_db", return_value=connection):
            response = self.client.get("/timeline?from_date=2026-08-01&to_date=2026-08-15&project_id=22")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"From date", response.data)
        self.assertIn(b"All my projects", response.data)
        filter_form = response.data.split(b'aria-label="Filter timeline"', 1)[1].split(b"</form>", 1)[0]
        self.assertLess(filter_form.index(b">Project<"), filter_form.index(b">From date<"))
        self.assertLess(filter_form.index(b">From date<"), filter_form.index(b">To date<"))
        query, parameters = cursor.execute.call_args_list[-1].args
        self.assertIn("te.start_timestamp::date >= %s", query)
        self.assertIn("te.start_timestamp::date <= %s", query)
        self.assertIn("te.project_id = %s", query)
        self.assertEqual(parameters, (7, 7, "2026-08-01", "2026-08-15", 22))

    def test_timeline_searches_text_and_filters_by_owned_labels(self):
        self.sign_in()
        entry_start = datetime(2026, 8, 10, 9, 0, tzinfo=timezone.utc)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = [
            [
                (
                    22,
                    "Course planning",
                    [
                        {"label_id": 3, "name": "Billable"},
                        {"label_id": 9, "name": "Research"},
                    ],
                )
            ],
            [
                (
                    8,
                    22,
                    "Course planning",
                    entry_start,
                    entry_start + timedelta(hours=1),
                    "Write brief",
                    "Drafted the research plan.",
                    [],
                    [{"label_id": 9, "name": "Research"}],
                )
            ],
        ]

        with patch("momentum.routes.time_entries.get_db", return_value=connection):
            response = self.client.get("/timeline?query=research&label_ids=9&label_ids=999")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'placeholder="Activity, description, project"', response.data)
        self.assertIn(b"matches any selected label", response.data)
        self.assertIn(b"Research", response.data)
        query, parameters = cursor.execute.call_args_list[-1].args
        self.assertIn("te.activity ILIKE %s", query)
        self.assertIn("time_entry_labels AS tel", query)
        self.assertEqual(parameters, (7, 7, "%research%", "%research%", "%research%", [9]))

    def test_no_entries_message_is_shown(self):
        self.sign_in()
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = [[], []]

        with patch("momentum.routes.time_entries.get_db", return_value=connection):
            response = self.client.get("/timeline")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"No time entries match these filters", response.data)

    def test_calendar_requires_login(self):
        response = self.client.get("/calendar")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login?next=/calendar")

    def test_calendar_shows_eligible_entries_for_requested_week(self):
        self.sign_in()
        start = datetime(2026, 8, 18, 9, 0, tzinfo=timezone.utc)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [
            (8, 22, "Course planning", start, start + timedelta(minutes=90), "Planning", "Prepared sprint goals."),
        ]

        with patch("momentum.routes.time_entries.get_db", return_value=connection):
            response = self.client.get("/calendar?week=2026-08-18")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"My calendar", response.data)
        self.assertIn(b"August 2026", response.data)
        self.assertIn(b"picker-months", response.data)
        self.assertIn(b"picker=open", response.data)
        self.assertIn(b'event.key === "Escape"', response.data)
        self.assertIn(b"Planning", response.data)
        self.assertIn(b"Course planning", response.data)
        self.assertIn(b"calendar-time-axis", response.data)
        self.assertIn(b"12 AM", response.data)
        self.assertIn(b"9 AM", response.data)
        self.assertIn(b"11 PM", response.data)
        self.assertIn(b"height: 66.0px", response.data)
        query, parameters = cursor.execute.call_args.args
        self.assertIn("pm.role IN ('owner', 'collaborator')", query)
        self.assertIn("te.end_timestamp > %s", query)
        self.assertEqual(parameters[:2], (7, 7))

    def test_calendar_wraps_overnight_entry_into_next_day(self):
        self.sign_in()
        start = datetime(2026, 8, 18, 9, 30, tzinfo=timezone.utc)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [
            (9, 22, "Accessibility audit", start, start + timedelta(hours=12), "Overnight review", None),
        ]

        with patch("momentum.routes.time_entries.get_db", return_value=connection):
            response = self.client.get("/calendar?week=2026-08-17")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data.count(b'class="calendar-entry calendar-entry-'), 2
        )
        self.assertIn(b"Continues next day", response.data)
        self.assertIn(b"Continued from previous day", response.data)
        self.assertNotIn(b"AM +1", response.data)

    def test_calendar_entries_include_accessible_click_details(self):
        self.sign_in()
        start = datetime(2026, 8, 18, 9, 0, tzinfo=timezone.utc)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [
            (
                8,
                22,
                "Course planning",
                start,
                start + timedelta(minutes=10),
                "Quick review",
                "Checked the release notes.",
            )
        ]

        with patch("momentum.routes.time_entries.get_db", return_value=connection):
            response = self.client.get("/calendar?week=2026-08-17")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'class="calendar-entry-dialog"', response.data)
        self.assertIn(b'aria-haspopup="dialog"', response.data)
        self.assertNotIn(b'calendar-entry-tooltip', response.data)
        self.assertIn(b"<dt>Project</dt>", response.data)
        self.assertIn(b"<dt>Time</dt>", response.data)
        self.assertIn(b"<dt>Description</dt>", response.data)
        self.assertIn(b"Course planning", response.data)
        self.assertIn(b"Quick review", response.data)
        self.assertIn(b"Checked the release notes.", response.data)
        self.assertIn(b"calendar-entry-compact", response.data)
        self.assertIn(b"height: 16", response.data)
        self.assertNotIn(b"calendar-entry-details", response.data)
        self.assertIn(b"calendar-day-clickable", response.data)
        self.assertIn(b"calendar-slot-selection", response.data)
        self.assertIn(b"dblclick", response.data)
        self.assertIn(b"start_time", response.data)
        self.assertIn(b'draggable="true"', response.data)
        self.assertIn(b"calendar-resize-handle", response.data)

    def test_calendar_entry_does_not_offer_contextually_incorrect_quick_update(self):
        self.sign_in()
        start = datetime(2026, 8, 18, 9, 0, tzinfo=timezone.utc)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [(8, 22, "Course planning", start, start + timedelta(hours=1), "Planning", "Notes")]
        with patch("momentum.routes.time_entries.get_db", return_value=connection), patch(
            "momentum.routes.time_entries.entry_is_active", return_value=True
        ):
            response = self.client.get("/calendar?week=2026-08-17")
        self.assertNotIn(b"Finish now", response.data)
        self.assertNotIn(b'/time-entries/8/finish', response.data)

    def test_calendar_day_view_filters_projects_and_preserves_navigation(self):
        self.sign_in()
        start = datetime(2026, 8, 18, 9, 0, tzinfo=timezone.utc)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = [
            [(22, "Course planning"), (23, "Accessibility audit")],
            [
                (8, 22, "Course planning", start, start + timedelta(hours=1), "Planning", None),
                (9, 23, "Accessibility audit", start, start + timedelta(hours=1), "Review", None),
            ],
        ]

        with patch("momentum.routes.time_entries.get_db", return_value=connection):
            response = self.client.get("/calendar?view=day&date=2026-08-18&projects=22")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Daily view", response.data)
        self.assertIn(b"Planning", response.data)
        self.assertNotIn(b">Review</strong>", response.data)
        self.assertIn(b"projects=22", response.data)
        self.assertIn(b"1.00h", response.data)
        self.assertIn(b"Show full day", response.data)

    def test_duplicate_opens_prefilled_record_form(self):
        self.sign_in()
        start = datetime(2026, 8, 18, 9, 0, tzinfo=timezone.utc)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (
            8, 22, "Course planning", start, start + timedelta(hours=1),
            "Planning", "Sprint goals",
        )

        with patch("momentum.routes.time_entries.get_db", return_value=connection):
            response = self.client.get("/time-entries/8/duplicate")

        self.assertEqual(response.status_code, 302)
        self.assertIn("/timeline/time-entries/new?", response.headers["Location"])
        self.assertIn("project_id=22", response.headers["Location"])
        self.assertIn("activity=Planning", response.headers["Location"])


if __name__ == "__main__":
    unittest.main()
