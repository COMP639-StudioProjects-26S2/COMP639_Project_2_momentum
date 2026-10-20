"""Acceptance tests for CMP2-36 custom export field selection."""

import csv
import io
import unittest
from unittest.mock import patch

from momentum import create_app
from momentum.services.reporting import CUSTOM_EXPORT_FIELDS

ENTRY = (
    "Alpha",
    "reporter",
    "2026-10-01 09:00:00",
    "2026-10-01 10:30:00",
    "Review",
    "Ready",
    "1.50",
)


class CustomiseExportFieldsTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 42
            session["username"] = "reporter"

    def patches(self, entries=None):
        return (
            patch(
                "momentum.routes.reports.effective_subscription_tier",
                return_value="premium",
            ),
            patch(
                "momentum.routes.reports.get_custom_exportable_projects",
                return_value=[(1, "Alpha", False)],
            ),
            patch(
                "momentum.routes.reports.valid_custom_export_projects",
                return_value=True,
            ),
            patch(
                "momentum.routes.reports.get_custom_export_data",
                return_value=entries or [],
            ),
        )

    @staticmethod
    def form(**overrides):
        values = {
            "project_ids": ["1"],
            "start_date": "2026-10-01",
            "end_date": "2026-10-02",
            "fields": [
                "project",
                "user",
                "start_time",
                "end_time",
                "activity",
                "description",
                "duration",
            ],
            "action": "download",
        }
        values.update(overrides)
        return values

    def test_page_lists_all_server_allowed_fields_and_formats(self):
        tier, projects, valid, data = self.patches()
        with tier, projects, valid, data:
            response = self.client.get("/reports/custom")

        self.assertEqual(response.status_code, 200)
        for key, field in CUSTOM_EXPORT_FIELDS.items():
            self.assertIn(f'value="{key}"'.encode(), response.data)
            self.assertIn(field["label"].encode(), response.data)

    def test_csv_contains_only_selected_fields_in_server_order(self):
        tier, projects, valid, data = self.patches([ENTRY])
        with tier, projects, valid, data:
            response = self.client.post(
                "/reports/custom",
                data=self.form(fields=["duration", "project", "activity"]),
            )

        rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(
            rows, [["Project", "Activity", "Duration"], ["Alpha", "Review", "1.50"]]
        )

    def test_unknown_field_is_rejected_before_querying_entries(self):
        tier, projects, valid, data = self.patches([ENTRY])
        with tier, projects, valid, data as data_mock:
            response = self.client.post(
                "/reports/custom",
                data=self.form(fields=["project", "password_hash"]),
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"available custom export fields", response.data)
        data_mock.assert_not_called()

    def test_preview_uses_selected_columns(self):
        tier, projects, valid, data = self.patches([ENTRY])
        with tier, projects, valid, data:
            response = self.client.post(
                "/reports/custom",
                data=self.form(fields=["project", "duration"], action="preview"),
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Alpha", response.data)
        self.assertIn(b"1.50", response.data)
        self.assertNotIn(b"reporter</td>", response.data)


if __name__ == "__main__":
    unittest.main()
