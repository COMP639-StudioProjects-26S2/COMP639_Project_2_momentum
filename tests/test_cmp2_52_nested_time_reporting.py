import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from momentum import create_app
from momentum.project_hierarchy import (
    expand_accessible_project_ids,
    include_subprojects_requested,
)


ROOT = Path(__file__).resolve().parents[1]


class NestedTimeReportingTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "owner"

    def test_include_subprojects_is_explicit(self):
        self.assertTrue(include_subprojects_requested({"include_subprojects": "1"}))
        self.assertFalse(include_subprojects_requested({}))

    def test_descendant_expansion_is_access_filtered(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [(10,), (12,), (14,)]
        self.assertEqual(
            expand_accessible_project_ids(7, [10], connection), [10, 12, 14]
        )
        query, params = cursor.execute.call_args.args
        self.assertIn("WITH RECURSIVE descendants", query)
        self.assertIn("pm.role IN ('owner', 'collaborator')", query)
        self.assertEqual(params, ([10], 7))

    def test_standard_report_can_include_accessible_descendants(self):
        entries = [("s", "e", "Parent / Child", "Work", "", "1.00", "Owner")]
        with (
            patch("momentum.routes.reports.verify_user_projects", return_value=True),
            patch("momentum.routes.reports.expand_accessible_project_ids", return_value=[3, 4]) as expand,
            patch("momentum.routes.reports.get_csv_export_data", return_value=entries) as load,
            patch("momentum.routes.reports.get_exportable_projects", return_value=[(3, "Parent")]),
        ):
            response = self.client.post("/reports/export", data={
                "start_date": "2026-10-01", "end_date": "2026-10-08",
                "project_ids": ["3"], "include_subprojects": "1", "action": "preview",
            })
        self.assertEqual(response.status_code, 200)
        expand.assert_called_once_with(7, [3])
        self.assertEqual(load.call_args.args[-1], [3, 4])
        self.assertIn(b"Level 2", response.data)
        self.assertIn(b"top-level project to the selected project", response.data)
        self.assertIn(b"report-project-path-current", response.data)
        self.assertIn(b"Parent</span>", response.data)
        self.assertIn(b"Child</span>", response.data)

    def test_forms_explain_descendant_scope(self):
        with patch("momentum.routes.reports.get_exportable_projects", return_value=[(3, "Parent")]):
            response = self.client.get("/reports/export")
        self.assertIn(b'name="include_subprojects"', response.data)
        self.assertIn(b"accessible sub-projects", response.data)

    def test_custom_report_combines_descendants_with_label_filter(self):
        with (
            patch("momentum.routes.reports.effective_subscription_tier", return_value="premium"),
            patch(
                "momentum.routes.reports.get_custom_exportable_projects",
                return_value=[(3, "Parent", False, [{"label_id": 9, "name": "Billable"}])],
            ),
            patch(
                "momentum.routes.reports.validate_custom_export_form",
                return_value=([], [3], "2026-10-01", "2026-10-08"),
            ),
            patch(
                "momentum.routes.reports.expand_accessible_project_ids",
                return_value=[3, 4],
            ) as expand,
            patch("momentum.routes.reports.get_custom_export_data", return_value=[]) as load,
        ):
            response = self.client.post(
                "/reports/custom",
                data={
                    "start_date": "2026-10-01",
                    "end_date": "2026-10-08",
                    "project_ids": ["3"],
                    "fields": ["project", "labels"],
                    "label_ids": ["9"],
                    "include_subprojects": "1",
                    "action": "preview",
                },
            )

        self.assertEqual(response.status_code, 200)
        expand.assert_called_once_with(7, [3])
        load.assert_called_once_with(
            7, [3, 4], "2026-10-01", "2026-10-08", ["9"]
        )
        self.assertIn(b'name="include_subprojects"', response.data)
        self.assertIn(b'name="label_ids"', response.data)

    def test_migration_builds_only_accessible_path_names(self):
        sql = (ROOT / "sql" / "009_nested_project_time_reporting.sql").read_text(encoding="utf-8")
        self.assertIn("accessible_project_path", sql)
        self.assertIn("WITH RECURSIVE ancestors", sql)
        self.assertIn("pm.user_id = p_user_id", sql)
        self.assertIn("string_agg", sql)


if __name__ == "__main__":
    unittest.main()
