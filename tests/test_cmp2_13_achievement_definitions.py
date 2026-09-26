import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

import psycopg2

from momentum import create_app
from momentum.routes.achievement_definitions import (
    code_from_name,
    validate_achievement_form,
)


ACHIEVEMENT_ROW = (
    12,
    "first_project",
    "First project",
    "Create your first project.",
    "/static/images/achievements/first-project.svg",
    "created_projects",
    Decimal("1.00"),
    10,
    True,
)


class AchievementDefinitionTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()

    def sign_in(self):
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "admin"

    @staticmethod
    def connection(fetchone_values=None, fetchall_values=None, rowcount=1):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = fetchone_values or []
        cursor.fetchall.return_value = fetchall_values or []
        cursor.rowcount = rowcount
        return connection, cursor

    @staticmethod
    def valid_form(**overrides):
        form = {
            "name": "First project",
            "description": "Create your first project.",
            "icon_path": "/static/images/achievements/first-project.svg",
            "trigger_type": "created_projects",
            "target_value": "1",
            "points": "10",
        }
        form.update(overrides)
        return form

    def test_routes_are_registered(self):
        rules = {rule.rule for rule in self.app.url_map.iter_rules()}
        self.assertIn("/admin/achievements/", rules)
        self.assertIn("/admin/achievements/new", rules)
        self.assertIn("/admin/achievements/<int:achievement_id>/edit", rules)
        self.assertIn("/admin/achievements/<int:achievement_id>/status", rules)

    def test_guest_is_redirected_to_login(self):
        response = self.client.get("/admin/achievements/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

    def test_signed_in_non_admin_is_forbidden(self):
        self.sign_in()
        connection, _ = self.connection(fetchone_values=[(False,)])
        with patch(
            "momentum.routes.achievement_definitions.get_db",
            return_value=connection,
        ):
            response = self.client.get("/admin/achievements/")
        self.assertEqual(response.status_code, 403)

    def test_admin_can_list_active_and_inactive_definitions(self):
        self.sign_in()
        inactive = (*ACHIEVEMENT_ROW[:-1], False)
        connection, cursor = self.connection(
            fetchone_values=[(True,)],
            fetchall_values=[ACHIEVEMENT_ROW, inactive],
        )
        with patch(
            "momentum.routes.achievement_definitions.get_db",
            return_value=connection,
        ):
            response = self.client.get("/admin/achievements/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"First project", response.data)
        self.assertIn(b"Active", response.data)
        self.assertIn(b"Inactive", response.data)
        self.assertIn("ORDER BY is_active DESC", cursor.execute.call_args_list[-1].args[0])

    def test_required_fields_and_numeric_values_are_validated(self):
        values, errors = validate_achievement_form(
            self.valid_form(
                name="",
                description="",
                icon_path="",
                trigger_type="Bad trigger",
                target_value="0",
                points="-1",
            )
        )
        self.assertEqual(values["name"], "")
        self.assertIn("Name is required.", errors)
        self.assertIn("Description is required.", errors)
        self.assertIn("Icon is required.", errors)
        self.assertTrue(any("Trigger must" in error for error in errors))
        self.assertIn("Target must be a number greater than zero.", errors)
        self.assertIn("Points must be a whole number of zero or more.", errors)

    def test_admin_can_create_a_definition(self):
        self.sign_in()
        connection, cursor = self.connection(fetchone_values=[(True,), None, (12,)])
        with patch(
            "momentum.routes.achievement_definitions.get_db",
            return_value=connection,
        ):
            response = self.client.post(
                "/admin/achievements/new",
                data=self.valid_form(),
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/admin/achievements/")
        insert_call = next(
            call for call in cursor.execute.call_args_list
            if "INSERT INTO achievement_definitions" in call.args[0]
        )
        self.assertEqual(insert_call.args[1][0], "first_project")
        self.assertEqual(insert_call.args[1][5], Decimal("1"))
        connection.commit.assert_called_once()

    def test_duplicate_name_returns_a_clear_error(self):
        self.sign_in()
        connection, cursor = self.connection(fetchone_values=[(True,), None])

        def execute(query, values=None):
            if "INSERT INTO achievement_definitions" in query:
                raise psycopg2.IntegrityError("duplicate")

        cursor.execute.side_effect = execute
        with patch(
            "momentum.routes.achievement_definitions.get_db",
            return_value=connection,
        ):
            response = self.client.post(
                "/admin/achievements/new",
                data=self.valid_form(),
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"achievement with that name already exists", response.data)
        connection.rollback.assert_called_once()

    def test_admin_can_edit_a_definition_without_changing_its_code(self):
        self.sign_in()
        connection, cursor = self.connection(fetchone_values=[(True,), ACHIEVEMENT_ROW])
        with patch(
            "momentum.routes.achievement_definitions.get_db",
            return_value=connection,
        ):
            response = self.client.post(
                "/admin/achievements/12/edit",
                data=self.valid_form(name="First workspace", target_value="2"),
            )

        self.assertEqual(response.status_code, 302)
        update_call = next(
            call for call in cursor.execute.call_args_list
            if "UPDATE achievement_definitions" in call.args[0]
        )
        self.assertNotIn("code =", update_call.args[0])
        self.assertEqual(update_call.args[1][-1], 12)
        connection.commit.assert_called_once()

    def test_deactivation_updates_status_without_deleting_definition(self):
        self.sign_in()
        connection, cursor = self.connection(fetchone_values=[(True,)])
        with patch(
            "momentum.routes.achievement_definitions.get_db",
            return_value=connection,
        ):
            response = self.client.post(
                "/admin/achievements/12/status",
                data={"action": "deactivate"},
            )

        self.assertEqual(response.status_code, 302)
        query, values = cursor.execute.call_args_list[-1].args
        self.assertIn("SET is_active = %s", query)
        self.assertNotIn("DELETE", query.upper())
        self.assertEqual(values, (False, 12))
        connection.commit.assert_called_once()

    def test_schema_enforces_unique_names_and_active_state(self):
        schema = Path("sql/004_gamification.sql").read_text(encoding="utf-8")
        self.assertIn("LOWER(name)", schema)
        self.assertIn("is_active BOOLEAN NOT NULL DEFAULT TRUE", schema)
        self.assertIn("target_value NUMERIC(12,2)", schema)
        self.assertIn("CREATE TABLE IF NOT EXISTS user_achievements", schema)
        self.assertIn("CREATE TABLE IF NOT EXISTS user_goals", schema)
        self.assertIn("prevent_inactive_achievement_unlock", schema)
        self.assertIn("notification_seen_at TIMESTAMPTZ", schema)
        self.assertIn("WHERE is_active", schema)
        for admin_username in (
            "demo_user_1",
            "demo_user_2",
            "liam.chen",
            "sophie.martin",
            "caleb.young",
        ):
            self.assertIn(f"'{admin_username}'", schema)
        for achievement_code in (
            "first_project",
            "first_time_entry",
            "detailed_tracker",
        ):
            self.assertIn(f"'{achievement_code}'", schema)
        self.assertIn("'owned_projects'", schema)
        self.assertIn("'completed_time_entries'", schema)
        self.assertNotIn("meaningful_description", schema)
        self.assertIn("WITH demo_users AS", schema)
        self.assertIn("LOWER(email) LIKE '%@momentum.local'", schema)
        self.assertIn("ON CONFLICT (user_id, achievement_id) DO UPDATE", schema)

    def test_code_generation_is_stable_and_machine_readable(self):
        self.assertEqual(code_from_name("  First Project!  "), "first_project")


if __name__ == "__main__":
    unittest.main()
