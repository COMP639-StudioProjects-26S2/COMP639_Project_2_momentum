"""Acceptance tests for CMP2-35 selected custom CSV data."""

import csv
import io
import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app


class SelectCustomExportDataTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 42
            session["username"] = "reporter"

    @staticmethod
    def connection(tier="premium"):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (tier,)
        return connection, cursor

    def test_authorised_active_user_sees_active_and_archived_projects(self):
        connection, cursor = self.connection()
        cursor.fetchall.return_value = [(1, "Alpha", False), (2, "Old work", True)]
        with patch("momentum.routes.reports.get_db", return_value=connection):
            response = self.client.get("/reports/custom")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Alpha", response.data)
        self.assertIn(b"Old work", response.data)
        self.assertIn(b"Archived", response.data)

    def test_invalid_date_order_is_rejected_before_entry_query(self):
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [("premium",), (1,)]
        cursor.fetchall.return_value = [(1, "Alpha", False)]
        with patch("momentum.routes.reports.get_db", return_value=connection):
            response = self.client.post(
                "/reports/custom",
                data={"project_ids": ["1"], "start_date": "2026-10-03", "end_date": "2026-10-02", "fields": ["project"]},
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"End date cannot be earlier than start date.", response.data)
        self.assertFalse(any("FROM time_entries" in call.args[0] for call in cursor.execute.call_args_list))

    def test_inaccessible_project_is_rejected_without_exporting_data(self):
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [("premium",), (0,)]
        cursor.fetchall.return_value = []
        with patch("momentum.routes.reports.get_db", return_value=connection):
            response = self.client.post(
                "/reports/custom",
                data={"project_ids": ["999"], "start_date": "2026-10-01", "end_date": "2026-10-02", "fields": ["project"]},
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"You cannot export data", response.data)
        self.assertFalse(any("FROM time_entries" in call.args[0] for call in cursor.execute.call_args_list))

    def test_download_contains_only_selected_detailed_entries(self):
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [("premium",), (2,)]
        cursor.fetchall.side_effect = [
            [(1, "Alpha", False), (2, "Beta", True)],
            [("Alpha", "reporter", "2026-10-01 09:00:00", "2026-10-01 10:30:00", "Review", "Ready", "1.50")],
        ]
        with patch("momentum.routes.reports.get_db", return_value=connection):
            response = self.client.post(
                "/reports/custom",
                data={"project_ids": ["1", "2"], "start_date": "2026-10-01", "end_date": "2026-10-02", "fields": ["project", "activity"], "action": "download"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "text/csv")
        rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(rows[0], ["Project", "Activity"])
        self.assertEqual(rows[1], ["Alpha", "Review"])
        query, params = cursor.execute.call_args_list[-1].args
        self.assertIn("te.project_id = ANY(%s::bigint[])", query)
        self.assertEqual(params[1], [1, 2])

    def test_no_matching_records_preview_shows_clear_message(self):
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [("trial",), (1,)]
        cursor.fetchall.side_effect = [[(1, "Alpha", False)], []]
        with patch("momentum.routes.reports.get_db", return_value=connection):
            response = self.client.post(
                "/reports/custom",
                data={"project_ids": ["1"], "start_date": "2026-10-01", "end_date": "2026-10-02", "fields": ["project"], "action": "preview"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"No time entries match", response.data)

    def test_custom_export_can_filter_and_include_personal_labels(self):
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [("premium",), (1,), (1,)]
        cursor.fetchall.side_effect = [
            [
                (
                    1,
                    "Alpha",
                    False,
                    [{"label_id": 3, "name": "Billable"}],
                )
            ],
            [
                (
                    "Alpha", "reporter", "2026-10-01 09:00:00",
                    "2026-10-01 10:30:00", "Review", "Ready", "1.50", "Billable",
                )
            ],
        ]
        with patch("momentum.routes.reports.get_db", return_value=connection):
            response = self.client.post(
                "/reports/custom",
                data={
                    "project_ids": ["1"], "label_ids": ["3"],
                    "start_date": "2026-10-01", "end_date": "2026-10-02",
                    "fields": ["project", "labels"], "action": "download",
                },
            )

        self.assertEqual(response.status_code, 200)
        rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(rows, [["Project", "Labels"], ["Alpha", "Billable"]])
        query, parameters = cursor.execute.call_args_list[-1].args
        self.assertIn("selected_labels.label_id = ANY(%s::bigint[])", query)
        self.assertIn("te.project_id = ANY(%s::bigint[])", query)
        self.assertEqual(parameters[-2:], (["3"], ["3"]))


if __name__ == "__main__":
    unittest.main()
