import unittest
from pathlib import Path
from unittest.mock import MagicMock

from momentum.routes.projects import (
    hierarchy_error_message,
    parse_parent_project_id,
    validate_parent_choice,
)


ROOT = Path(__file__).resolve().parents[1]


class NestedProjectHierarchyTests(unittest.TestCase):
    def test_parent_id_is_optional_and_rejects_invalid_values(self):
        errors = []
        self.assertIsNone(parse_parent_project_id({}, errors))
        self.assertEqual(errors, [])

        errors = []
        self.assertIsNone(parse_parent_project_id({"parent_project_id": "nope"}, errors))
        self.assertEqual(errors, ["Select a valid parent project."])

    def test_free_account_cannot_select_a_parent(self):
        cursor = MagicMock()
        errors = []
        validate_parent_choice(cursor, 7, 12, False, errors)
        self.assertIn("active Trial or Premium", errors[0])
        cursor.execute.assert_not_called()

    def test_parent_must_be_accessible(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        errors = []
        validate_parent_choice(cursor, 7, 12, True, errors)
        self.assertEqual(errors, ["Select a parent project you can access."])

    def test_migration_enforces_subscription_cycles_and_four_levels(self):
        sql = (ROOT / "sql" / "007_nested_project_hierarchies.sql").read_text(
            encoding="utf-8"
        )
        self.assertIn("subscription_tier_at(owner_id)", sql)
        self.assertIn("Project hierarchy cannot contain a cycle", sql)
        self.assertIn("ancestor_depth + descendant_depth > 4", sql)
        self.assertIn("parent_project_id", sql)

    def test_database_errors_are_safe_to_show(self):
        message = hierarchy_error_message(
            RuntimeError("Project hierarchy cannot be more than four levels")
        )
        self.assertEqual(message, "Project hierarchy cannot be more than four levels.")


if __name__ == "__main__":
    unittest.main()
