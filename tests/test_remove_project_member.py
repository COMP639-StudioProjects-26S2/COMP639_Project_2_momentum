import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app


class RemoveProjectMemberTests(unittest.TestCase):
    """US29 - remove a collaborator or viewer from a project."""

    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        self.project_id = 8

    def log_in(self, user_id=1, username="owner"):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = username

    @staticmethod
    def connection():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def test_ac1_owner_sees_remove_option_for_collaborator_and_viewer_only(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Alpha", "owner", "Demo")
        cursor.fetchall.return_value = [
            (1, "owner", "owner@example.com", "owner", None),
            (2, "casey", "casey@example.com", "collaborator", None),
            (3, "riley", "riley@example.com", "viewer", None),
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get(f"/projects/{self.project_id}/members")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.count(b"Remove member"), 2)
        self.assertNotIn(
            f'/projects/{self.project_id}/members/1/remove'.encode(),
            response.data,
        )

    def test_ac2_remove_action_requires_confirmation(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Alpha", "owner", "Demo")
        cursor.fetchall.return_value = [
            (1, "owner", "owner@example.com", "owner", None),
            (2, "casey", "casey@example.com", "collaborator", None),
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get(f"/projects/{self.project_id}/members")

        self.assertIn(b'class="confirm-action d-inline"', response.data)
        self.assertIn(b'data-confirm="Remove casey?"', response.data)
        self.assertIn(b"project-members.js", response.data)

    def test_ac3_owner_removal_deletes_membership(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [
            ("owner",),
            ("casey", "collaborator"),
        ]

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(
                f"/projects/{self.project_id}/members/2/remove"
            )

        self.assertEqual(response.status_code, 302)
        delete_calls = [
            call for call in cursor.execute.call_args_list
            if "DELETE FROM project_members" in call.args[0]
        ]
        self.assertEqual(len(delete_calls), 1)
        self.assertEqual(
            delete_calls[0].args[1],
            (
                self.project_id,
                self.project_id,
                2,
                self.project_id,
                2,
                self.project_id,
                2,
            ),
        )
        connection.commit.assert_called_once()

    def test_ac3_removed_user_cannot_access_project_directly(self):
        self.log_in(user_id=2, username="casey")
        connection, cursor = self.connection()
        cursor.fetchone.return_value = None

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get(f"/projects/{self.project_id}")

        self.assertEqual(response.status_code, 403)

    def test_ac4_removal_does_not_delete_historical_time_entries(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [
            ("owner",),
            ("casey", "collaborator"),
        ]

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(
                f"/projects/{self.project_id}/members/2/remove"
            )

        self.assertEqual(response.status_code, 302)
        sql = " ".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertIn("DELETE FROM project_members", sql)
        self.assertNotIn("DELETE FROM time_entries", sql)
        self.assertNotIn("DELETE FROM users", sql)

    def test_self_leave_revokes_inherited_access_and_records_opt_out(self):
        self.log_in(user_id=3, username="riley")
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [("viewer",), ("riley", "viewer")]

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(
                f"/projects/{self.project_id}/members/3/remove"
            )

        self.assertEqual(response.status_code, 302)
        calls = cursor.execute.call_args_list
        opt_out = next(call for call in calls if "project_member_opt_outs" in call.args[0])
        grant_delete = next(
            call for call in calls
            if "DELETE FROM project_member_grants" in call.args[0]
        )
        membership_delete = next(
            call for call in calls
            if "DELETE FROM project_members" in call.args[0]
        )
        self.assertEqual(opt_out.args[1], (self.project_id, 3))
        self.assertEqual(grant_delete.args[1], (self.project_id, 3))
        self.assertEqual(membership_delete.args[1], (self.project_id, 3))
        self.assertNotIn("source_project_id", grant_delete.args[0])
        connection.commit.assert_called_once()

    def test_ac5_cancel_is_client_side_and_sends_no_removal_request(self):
        # Flask never receives a POST when window.confirm() returns false.
        # This test verifies merely loading the member page performs no write.
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Alpha", "owner", "Demo")
        cursor.fetchall.return_value = [
            (1, "owner", "owner@example.com", "owner", None),
            (2, "casey", "casey@example.com", "collaborator", None),
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get(f"/projects/{self.project_id}/members")

        self.assertEqual(response.status_code, 200)
        sql = " ".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertNotIn("DELETE FROM project_members", sql)
        connection.commit.assert_not_called()

    def test_ac6_owner_cannot_be_removed(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = ("owner",)

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(
                f"/projects/{self.project_id}/members/1/remove"
            )

        self.assertEqual(response.status_code, 302)
        sql = " ".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertNotIn("DELETE FROM project_members", sql)
        connection.commit.assert_not_called()

    def test_ac7_non_owner_cannot_remove_another_member(self):
        for actor_id, role in ((2, "collaborator"), (3, "viewer")):
            with self.subTest(role=role):
                self.log_in(actor_id, role)
                connection, cursor = self.connection()
                cursor.fetchone.return_value = (role,)

                with patch(
                    "momentum.routes.project_members.get_db", return_value=connection
                ):
                    response = self.client.post(
                        f"/projects/{self.project_id}/members/4/remove"
                    )

                self.assertEqual(response.status_code, 403)
                sql = " ".join(call.args[0] for call in cursor.execute.call_args_list)
                self.assertNotIn("DELETE FROM project_members", sql)
                connection.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
