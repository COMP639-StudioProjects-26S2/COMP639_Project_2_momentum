import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from momentum import create_app

ROOT = Path(__file__).resolve().parents[1]


class ShareNestedProjectsTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 1
            session["username"] = "owner"

    def test_add_member_form_offers_subproject_sharing(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (8, "Parent")
        cursor.fetchall.return_value = [(2, "casey")]
        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.get("/projects/8/members/add")
        self.assertIn(b"existing and future sub-projects", response.data)
        self.assertIn(b'name="share_subprojects"', response.data)

    def test_checked_scope_is_saved_as_a_direct_sharing_grant(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [(8, "Parent"), (2, "casey"), (8,)]
        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/members/add",
                data={
                    "user_id": "2",
                    "role": "viewer",
                    "share_subprojects": "1",
                },
            )
        self.assertEqual(response.status_code, 302)
        grant_call = next(
            call
            for call in cursor.execute.call_args_list
            if "INSERT INTO project_member_grants" in call.args[0]
        )
        self.assertEqual(grant_call.args[1], (8, 8, 2, "viewer", True))

    def test_migration_preserves_direct_access_and_propagates_down_only(self):
        sql = (ROOT / "sql" / "008_share_nested_projects.sql").read_text(
            encoding="utf-8"
        )
        self.assertIn("source_project_id", sql)
        self.assertIn("WITH RECURSIVE descendants", sql)
        self.assertIn("share_subprojects", sql)
        self.assertIn("source_project_id <> g.project_id", sql)
        self.assertNotIn("WITH RECURSIVE parents", sql)

    def test_viewer_role_is_materialized_without_escalation(self):
        sql = (ROOT / "sql" / "008_share_nested_projects.sql").read_text(
            encoding="utf-8"
        )
        self.assertIn("ELSE 'viewer'::project_role", sql)
        self.assertIn("COUNT(*) = 0 THEN NULL", sql)
        self.assertIn("project_member_grants_non_owner", sql)

    def test_membership_revocation_survives_hierarchy_refreshes(self):
        sql = (ROOT / "sql" / "010_project_membership_revocations.sql").read_text(
            encoding="utf-8"
        )
        self.assertIn("project_member_opt_outs", sql)
        self.assertIn("prevent_opted_out_project_grant", sql)
        self.assertIn("DELETE FROM project_members", sql)


if __name__ == "__main__":
    unittest.main()
