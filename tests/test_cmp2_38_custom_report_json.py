"""Acceptance tests for CMP2-38 custom report JSON exports."""

import json
import unittest
from unittest.mock import patch

from momentum import create_app


ENTRIES = [
    (
        "Alpha",
        "alex",
        "2026-10-01 09:00:00",
        "2026-10-01 10:30:00",
        "Build",
        "Implemented export",
        "1.50",
    ),
    (
        "Beta",
        "alex",
        "2026-10-01 13:00:00",
        "2026-10-01 13:45:00",
        "Review",
        "Reviewed report",
        "0.75",
    ),
]


class CustomReportJsonTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 42
            session["username"] = "alex"

    def patches(self, entries=None, authorised=True):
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
                return_value=authorised,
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
            "summarisation": "detailed",
            "fields": ["project", "start_time", "duration"],
            "export_format": "json",
            "action": "download",
        }
        values.update(overrides)
        return values

    def test_json_download_has_extension_content_type_and_valid_json(self):
        tier, projects, valid, data = self.patches()
        with tier, projects, valid, data:
            response = self.client.post("/reports/custom", data=self.form())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/json")
        self.assertIn(".json", response.headers["Content-Disposition"])
        self.assertIsInstance(json.loads(response.get_data(as_text=True)), dict)

    def test_detailed_json_respects_selected_fields_and_uses_iso_values(self):
        tier, projects, valid, data = self.patches([ENTRIES[0]])
        with tier, projects, valid, data:
            response = self.client.post("/reports/custom", data=self.form())

        payload = response.get_json()
        self.assertEqual(
            payload["data"],
            [{
                "project": "Alpha",
                "start_time": "2026-10-01T09:00:00",
                "duration": 1.5,
            }],
        )
        self.assertEqual(
            payload["report"]["fields"],
            ["project", "start_time", "duration"],
        )
        self.assertEqual(payload["report"]["duration_unit"], "decimal_hours")

    def test_daily_json_represents_all_selected_grouping_fields(self):
        tier, projects, valid, data = self.patches()
        with tier, projects, valid, data:
            response = self.client.post(
                "/reports/custom",
                data=self.form(
                    summarisation="daily",
                    fields=[],
                    group_by=["project", "activity", "user"],
                ),
            )

        payload = response.get_json()
        self.assertEqual(payload["report"]["summarisation"], "daily")
        self.assertEqual(
            payload["report"]["group_by"],
            ["project", "activity", "user"],
        )
        self.assertEqual(
            payload["report"]["fields"],
            ["date", "project", "activity", "user", "duration"],
        )
        self.assertEqual(
            set(payload["data"][0]),
            {"date", "project", "activity", "user", "duration"},
        )

    def test_json_metadata_respects_projects_and_date_range(self):
        tier, projects, valid, data = self.patches([])
        with tier, projects, valid, data:
            response = self.client.post(
                "/reports/custom",
                data=self.form(project_ids=["2"], start_date="2026-10-01", end_date="2026-10-01"),
            )

        report = response.get_json()["report"]
        self.assertEqual(report["project_ids"], [2])
        self.assertEqual(report["start_date"], "2026-10-01")
        self.assertEqual(report["end_date"], "2026-10-01")

    def test_page_explains_json_structure_dates_and_duration(self):
        tier, projects, valid, data = self.patches([])
        with tier, projects, valid, data:
            response = self.client.get("/reports/custom")

        self.assertIn(b"JSON structure and example", response.data)
        self.assertIn(b"ISO 8601", response.data)
        self.assertIn(b"decimal hours", response.data)
        self.assertIn(b'"data"', response.data)

    def test_inaccessible_project_cannot_be_exported_as_json(self):
        tier, projects, valid, data = self.patches(authorised=False)
        with tier, projects, valid, data as data_mock:
            response = self.client.post(
                "/reports/custom",
                data=self.form(project_ids=["999"]),
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"cannot export data", response.data)
        data_mock.assert_not_called()

    def test_unsupported_format_is_rejected(self):
        tier, projects, valid, data = self.patches()
        with tier, projects, valid, data as data_mock:
            response = self.client.post(
                "/reports/custom",
                data=self.form(export_format="yaml"),
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Choose CSV or JSON", response.data)
        data_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
