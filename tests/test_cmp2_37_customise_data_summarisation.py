"""Acceptance tests for CMP2-37 custom data summarisation."""

import csv
import io
import unittest
from decimal import Decimal
from unittest.mock import patch

from momentum import create_app
from momentum.services.reporting import summarise_custom_export_data

ENTRIES = [
    (
        "Alpha",
        "alex",
        "2026-10-01 09:00:00",
        "2026-10-01 10:30:00",
        "Build",
        "A",
        "1.50",
    ),
    (
        "Alpha",
        "alex",
        "2026-10-01 13:00:00",
        "2026-10-01 13:45:00",
        "Review",
        "B",
        "0.75",
    ),
    (
        "Beta",
        "alex",
        "2026-10-01 14:00:00",
        "2026-10-01 16:00:00",
        "Build",
        "C",
        "2.00",
    ),
    (
        "Alpha",
        "alex",
        "2026-10-02 09:00:00",
        "2026-10-02 09:30:00",
        "Build",
        "D",
        "0.50",
    ),
]


class CustomDataSummarisationTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 42
            session["username"] = "alex"

    def patches(self, entries=None):
        return (
            patch(
                "momentum.routes.reports.effective_subscription_tier",
                return_value="premium",
            ),
            patch(
                "momentum.routes.reports.get_custom_exportable_projects",
                return_value=[(1, "Alpha", False), (2, "Beta", False)],
            ),
            patch(
                "momentum.routes.reports.valid_custom_export_projects",
                return_value=True,
            ),
            patch(
                "momentum.routes.reports.get_custom_export_data",
                return_value=ENTRIES if entries is None else entries,
            ),
        )

    @staticmethod
    def form(**overrides):
        values = {
            "project_ids": ["1", "2"],
            "start_date": "2026-10-01",
            "end_date": "2026-10-02",
            "summarisation": "daily",
            "action": "download",
        }
        values.update(overrides)
        return values

    def test_page_offers_detailed_and_daily_modes_with_supported_groups(self):
        tier, projects, valid, data = self.patches([])
        with tier, projects, valid, data:
            response = self.client.get("/reports/custom")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Individual entries", response.data)
        self.assertIn(b"Daily totals", response.data)
        for group in (
            b'group_by" value="project"',
            b'group_by" value="activity"',
            b'group_by" value="user"',
        ):
            self.assertIn(group, response.data)
        self.assertIn(
            b"Detailed fields are unavailable for daily totals", response.data
        )

    def test_daily_summary_without_groups_returns_one_total_per_day(self):
        fields, rows = summarise_custom_export_data(ENTRIES, [])

        self.assertEqual(fields, ["date", "duration"])
        self.assertEqual(rows, [["2026-10-01", "4.25"], ["2026-10-02", "0.50"]])

    def test_daily_summary_supports_any_grouping_combination(self):
        fields, rows = summarise_custom_export_data(
            ENTRIES, ["user", "project", "activity"]
        )

        self.assertEqual(fields, ["date", "project", "activity", "user", "duration"])
        self.assertIn(["2026-10-01", "Alpha", "Build", "alex", "1.50"], rows)
        self.assertIn(["2026-10-01", "Beta", "Build", "alex", "2.00"], rows)

    def test_summarised_total_equals_total_of_individual_entries(self):
        _fields, rows = summarise_custom_export_data(ENTRIES, ["project"])

        summary_total = sum(Decimal(row[-1]) for row in rows)
        detail_total = sum(Decimal(entry[6]) for entry in ENTRIES)
        self.assertEqual(summary_total, detail_total)

    def test_entry_crossing_midnight_is_split_between_calendar_days(self):
        crossing_entry = [
            (
                "Alpha",
                "alex",
                "2026-10-01 23:30:00",
                "2026-10-02 01:00:00",
                "Build",
                "Late work",
                "1.50",
            )
        ]

        fields, rows = summarise_custom_export_data(crossing_entry, [])

        self.assertEqual(fields, ["date", "duration"])
        self.assertEqual(rows, [["2026-10-01", "0.50"], ["2026-10-02", "1.00"]])

    def test_csv_contains_date_every_group_and_duration(self):
        tier, projects, valid, data = self.patches()
        with tier, projects, valid, data:
            response = self.client.post(
                "/reports/custom",
                data=self.form(group_by=["project", "activity"]),
            )

        rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(rows[0], ["Date", "Project", "Activity", "Duration"])
        self.assertNotIn("User", rows[0])
        self.assertEqual(response.mimetype, "text/csv")

    def test_detailed_mode_remains_unaggregated(self):
        tier, projects, valid, data = self.patches([ENTRIES[0]])
        with tier, projects, valid, data:
            response = self.client.post(
                "/reports/custom",
                data=self.form(
                    summarisation="detailed",
                    fields=["project", "activity", "duration"],
                ),
            )

        rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(
            rows, [["Project", "Activity", "Duration"], ["Alpha", "Build", "1.50"]]
        )

    def test_modified_unsupported_group_is_rejected_before_data_query(self):
        tier, projects, valid, data = self.patches()
        with tier, projects, valid, data as data_mock:
            response = self.client.post(
                "/reports/custom",
                data=self.form(group_by=["project", "description"]),
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"available summary fields", response.data)
        data_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
