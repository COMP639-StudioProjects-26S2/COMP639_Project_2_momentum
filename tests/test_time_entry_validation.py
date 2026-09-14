"""Unit tests for the reusable SCRUM-50 overlap validation."""

import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock

from momentum.time_entry_validation import has_overlapping_time_entry


class TimeEntryOverlapValidationTests(unittest.TestCase):
    """Test the overlap query without requiring a running PostgreSQL database."""

    def setUp(self):
        """Create a mock database connection and cursor for each test."""
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value.__enter__.return_value

        self.start_timestamp = datetime(
            2026, 8, 15, 9, 0, tzinfo=timezone.utc
        )
        self.end_timestamp = datetime(
            2026, 8, 15, 10, 0, tzinfo=timezone.utc
        )

    def test_returns_true_when_an_overlap_exists(self):
        """The function should report an overlap when PostgreSQL finds one."""
        self.cursor.fetchone.return_value = (True,)

        result = has_overlapping_time_entry(
            self.connection,
            user_id=1,
            start_timestamp=self.start_timestamp,
            end_timestamp=self.end_timestamp,
        )

        self.assertTrue(result)

    def test_returns_false_when_no_overlap_exists(self):
        """The function should allow the entry when no conflict is found."""
        self.cursor.fetchone.return_value = (False,)

        result = has_overlapping_time_entry(
            self.connection,
            user_id=1,
            start_timestamp=self.start_timestamp,
            end_timestamp=self.end_timestamp,
        )

        self.assertFalse(result)

    def test_query_uses_strict_overlap_comparisons(self):
        """Strict < and > comparisons allow entries to touch at one endpoint."""
        self.cursor.fetchone.return_value = (False,)

        has_overlapping_time_entry(
            self.connection,
            user_id=1,
            start_timestamp=self.start_timestamp,
            end_timestamp=self.end_timestamp,
        )

        query, parameters = self.cursor.execute.call_args.args

        self.assertIn("start_timestamp < %s", query)
        self.assertIn("end_timestamp > %s", query)
        self.assertEqual(
            parameters,
            (1, self.end_timestamp, self.start_timestamp),
        )

    def test_query_is_not_limited_to_one_project(self):
        """An overlap must be rejected even when entries use different projects."""
        self.cursor.fetchone.return_value = (True,)

        has_overlapping_time_entry(
            self.connection,
            user_id=1,
            start_timestamp=self.start_timestamp,
            end_timestamp=self.end_timestamp,
        )

        query = self.cursor.execute.call_args.args[0]

        # SCRUM-50 checks all entries owned by the user, not one project.
        self.assertNotIn("project_id =", query)

    def test_edit_excludes_the_entry_being_modified(self):
        """Editing must not compare the time entry against itself."""
        self.cursor.fetchone.return_value = (False,)

        has_overlapping_time_entry(
            self.connection,
            user_id=1,
            start_timestamp=self.start_timestamp,
            end_timestamp=self.end_timestamp,
            exclude_entry_id=25,
        )

        query, parameters = self.cursor.execute.call_args.args

        self.assertIn("time_entry_id <> %s", query)
        self.assertEqual(
            parameters,
            (1, self.end_timestamp, self.start_timestamp, 25),
        )


if __name__ == "__main__":
    unittest.main()