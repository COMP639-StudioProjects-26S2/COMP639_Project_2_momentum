"""Acceptance tests for CMP2-53 personal labels on Time Entries."""

import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from werkzeug.datastructures import MultiDict

from momentum import create_app
from momentum.label_values import prepare_label_inputs, sync_label_assignments
from momentum.routes.labels import _label_name


LABELS = [
    {"label_id": 3, "name": "Billable", "selected": False},
    {"label_id": 9, "name": "Research", "selected": False},
]


class LabelValidationTests(unittest.TestCase):
    def test_labels_have_a_focused_non_conflicting_migration(self):
        root = Path(__file__).resolve().parents[1]
        migration = root / "sql" / "011_time_entry_labels.sql"
        sql = migration.read_text(encoding="utf-8")

        self.assertTrue(migration.exists())
        self.assertIn("CREATE TABLE IF NOT EXISTS labels", sql)
        self.assertIn("CREATE TABLE IF NOT EXISTS time_entry_labels", sql)
        self.assertIn("subscription_tier_at", sql)
        self.assertNotIn("parent_project_id", sql)

    def test_blank_name_is_rejected(self):
        name, errors = _label_name({"name": "   "})

        self.assertEqual(name, "")
        self.assertIn("Label name is required.", errors)

    def test_multiple_owned_labels_can_be_selected(self):
        inputs, label_ids, errors = prepare_label_inputs(
            LABELS,
            MultiDict([("label_ids", "3"), ("label_ids", "9")]),
        )

        self.assertEqual(errors, [])
        self.assertEqual(label_ids, [3, 9])
        self.assertTrue(all(label["selected"] for label in inputs))

    def test_duplicate_or_unowned_label_is_rejected(self):
        _inputs, _ids, errors = prepare_label_inputs(
            LABELS,
            MultiDict([("label_ids", "3"), ("label_ids", "3"), ("label_ids", "99")]),
        )

        self.assertIn("Each label can be applied only once to a Time Entry.", errors)
        self.assertIn("Choose only labels from your personal label list.", errors)

    def test_removing_a_label_only_deletes_its_association(self):
        cursor = MagicMock()
        saved = [dict(LABELS[0], selected=True), dict(LABELS[1], selected=True)]

        sync_label_assignments(cursor, 81, [9], saved)

        cursor.execute.assert_called_once()
        self.assertIn("DELETE FROM time_entry_labels", cursor.execute.call_args.args[0])
        self.assertEqual(cursor.execute.call_args.args[1], (81, 3))


class TimeEntryLabelRouteTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 7
            browser_session["username"] = "label.owner"
            browser_session["subscription_status"] = "premium"
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.cursor.fetchone.return_value = (81,)

    def test_active_subscriber_can_save_multiple_labels_with_new_entry(self):
        form = MultiDict(
            [
                ("entry_date", "2026-10-06"),
                ("end_date", "2026-10-06"),
                ("start_time", "09:00"),
                ("end_time", "10:00"),
                ("activity", "Draft report"),
                ("description", "Sprint report"),
                ("label_ids", "3"),
                ("label_ids", "9"),
            ]
        )
        with patch("momentum.routes.time_entries.get_db", return_value=self.connection), patch(
            "momentum.routes.time_entries.accessible_project",
            return_value=(22, "Project", "owner"),
        ), patch(
            "momentum.routes.time_entries.current_metric_form_state",
            return_value=(False, []),
        ), patch(
            "momentum.routes.time_entries.label_form_state",
            return_value=(True, LABELS),
        ), patch(
            "momentum.routes.time_entries.has_overlapping_time_entry",
            return_value=False,
        ), patch("momentum.routes.time_entries.award_achievements", return_value=[]):
            response = self.client.post("/projects/22/time-entries/new", data=form)

        self.assertEqual(response.status_code, 302)
        label_calls = [
            call for call in self.cursor.execute.call_args_list
            if "INSERT INTO time_entry_labels" in call.args[0]
        ]
        self.assertEqual([call.args[1] for call in label_calls], [(81, 3), (81, 9)])
        self.connection.commit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
