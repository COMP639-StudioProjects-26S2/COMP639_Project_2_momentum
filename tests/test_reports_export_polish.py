import unittest
from unittest.mock import patch

from momentum import create_app


class ReportsExportPolishTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "export.user"

    def test_export_form_has_preview_and_select_all(self):
        with patch(
            "momentum.routes.reports.get_exportable_projects",
            return_value=[(3, "Alpha"), (4, "Beta")],
        ):
            response = self.client.get("/reports/export")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Preview entries", response.data)
        self.assertIn(b"Select all", response.data)
        self.assertIn(b'id="selectAllProjects" checked', response.data)
        self.assertIn(b'value="3" id="proj_3" checked', response.data)
        self.assertIn(b'value="4" id="proj_4" checked', response.data)

    def test_preview_keeps_filters_without_downloading(self):
        entries = [(
            "2026-08-10 09:00:00", "2026-08-10 10:30:00", "Alpha",
            "Review", "Ready", "1.50", "Owner",
        )]
        with (
            patch("momentum.routes.reports.verify_user_projects", return_value=True),
            patch("momentum.routes.reports.get_csv_export_data", return_value=entries),
            patch("momentum.routes.reports.get_exportable_projects", return_value=[(3, "Alpha"), (4, "Beta")]),
        ):
            response = self.client.post(
                "/reports/export",
                data={
                    "start_date": "2026-08-01",
                    "end_date": "2026-08-31",
                    "project_ids": ["3"],
                    "action": "preview",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Content-Disposition", response.headers)
        self.assertIn(b"Matching time entries", response.data)
        self.assertIn(b'value="2026-08-01"', response.data)
        self.assertIn(b'value="3" id="proj_3" checked', response.data)

    def test_visual_report_uses_polished_chart_and_time_navigation(self):
        connection = unittest.mock.MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        with patch("momentum.routes.reports.get_db", return_value=connection):
            response = self.client.get("/reports/visual")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Daily time by project", response.data)
        self.assertIn(b"Quick date ranges", response.data)
        self.assertIn(b"Hours recorded each day", response.data)
        self.assertIn(b"No recorded time found", response.data)


if __name__ == "__main__":
    unittest.main()
