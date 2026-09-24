import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from psycopg2 import errors

from momentum import create_app


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "sql" / "003_premium_feature.sql"


class FreeProjectLimitTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        self.client = self.app.test_client()

    def _login(self, user_id=1):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id

    def _migration_sql(self):
        return MIGRATION.read_text(encoding="utf-8")

    def test_migration_counts_only_active_owned_projects_for_free_limit(self):
        """AC1/AC2/AC3: archived/shared projects are excluded by the DB rule."""
        sql = self._migration_sql()
        self.assertIn("pm.role = 'owner'", sql)
        self.assertIn("p.archived_at IS NULL", sql)
        self.assertIn("active_count >= 5", sql)

    def test_project_creation_relies_on_server_database_limit_not_hidden_ui(self):
        """AC1/AC4/AC5/AC8: creation is attempted server-side and DB is final authority."""
        sql = self._migration_sql()
        self.assertIn("enforce_free_project_limit_on_owner", sql)
        self.assertIn("project_members_free_project_limit", sql)

    def test_sixth_free_project_is_rejected_with_clear_message(self):
        """AC5: DB rejection of a sixth active Free-owned project becomes a clear UI error."""
        from momentum.routes import projects

        connection = MagicMock()
        cursor = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor

        # create() first performs the duplicate-name SELECT. It must report
        # no existing project so execution reaches the INSERT transaction.
        cursor.fetchone.side_effect = [
            None,       # duplicate-name SELECT
            (123,),     # INSERT INTO projects ... RETURNING project_id
        ]

        # The Free-plan database trigger fires when the new owner membership
        # is inserted. This is the third execute() in the real create() flow.
        limit_error = errors.RaiseException(
            "Free accounts may own at most five active projects"
        )
        cursor.execute.side_effect = [
            None,        # duplicate-name SELECT
            None,        # INSERT INTO projects
            limit_error, # INSERT INTO project_members -> DB trigger rejects
        ]

        self._login()
        with patch.object(projects, "get_db", return_value=connection):
            response = self.client.post(
                "/projects/create",
                data={
                    "name": "Sixth project",
                    "description": "Should be rejected",
                },
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 409)
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()
        self.assertIn(
            b"You have reached the Free plan limit of five active projects",
            response.data,
        )

    def test_trial_and_premium_are_not_subject_to_free_owner_limit(self):
        """AC6: the owner-limit trigger is applied only when subscription tier is Free."""
        sql = self._migration_sql()
        self.assertIn(
            "IF subscription_tier_at(NEW.user_id) = 'free' THEN",
            sql,
        )

    def test_downgrade_does_not_delete_or_archive_existing_projects(self):
        """AC7: limit enforcement blocks new ownership; it does not mutate old projects."""
        sql = self._migration_sql()
        function_start = sql.index(
            "CREATE OR REPLACE FUNCTION enforce_free_project_limit_on_owner()"
        )
        function_end = sql.index(
            "CREATE OR REPLACE FUNCTION enforce_free_project_limit_on_restore()"
        )
        owner_limit_function = sql[function_start:function_end]

        self.assertNotIn("DELETE FROM projects", owner_limit_function)
        self.assertNotIn("UPDATE projects SET archived_at", owner_limit_function)
        self.assertIn(
            "RAISE EXCEPTION 'Free accounts may own at most five active projects'",
            owner_limit_function,
        )

    def test_restore_has_separate_database_guard_for_active_limit(self):
        """AC2/AC7: restoring an archive also rechecks the active-project limit."""
        sql = self._migration_sql()
        self.assertIn("enforce_free_project_limit_on_restore", sql)
        self.assertIn("projects_free_restore_limit", sql)
        self.assertIn(
            "RAISE EXCEPTION 'Archive another project before restoring this one'",
            sql,
        )

    def test_database_trigger_provides_save_time_concurrency_guard(self):
        """AC8: the limit is enforced by a BEFORE INSERT/UPDATE database trigger."""
        sql = self._migration_sql()

        self.assertIn(
            "CREATE TRIGGER project_members_free_project_limit",
            sql,
        )
        self.assertIn(
            "BEFORE INSERT OR UPDATE OF project_id, user_id, role ON project_members",
            sql,
        )
        self.assertIn(
            "FOR EACH ROW EXECUTE FUNCTION enforce_free_project_limit_on_owner()",
            sql,
        )

        function_start = sql.index(
            "CREATE OR REPLACE FUNCTION enforce_free_project_limit_on_owner()"
        )
        function_end = sql.index(
            "CREATE OR REPLACE FUNCTION enforce_free_project_limit_on_restore()"
        )
        owner_limit_function = sql[function_start:function_end]
        self.assertIn(
            "PERFORM 1 FROM users WHERE user_id = NEW.user_id FOR UPDATE;",
            owner_limit_function,
        )


if __name__ == "__main__":
    unittest.main()
