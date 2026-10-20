import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app

PROJECT_ID = 101


class ProjectMembershipPermissionTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        self.members_url = f"/projects/{PROJECT_ID}/members"

    def select_user(self, user_id):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = f"user-{user_id}"

    @staticmethod
    def member_page_connection(role):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (101, "Shared project", role, "Demo")
        cursor.fetchall.return_value = [
            (1, "owner", "owner@example.com", "owner", None),
            (11, "collaborator", "c@example.com", "collaborator", None),
        ]
        return connection

    def assert_no_membership_write(self, cursor, connection):
        executed_sql = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertFalse(
            any(
                statement in query
                for query in executed_sql
                for statement in (
                    "INSERT INTO project_members",
                    "UPDATE project_members",
                    "DELETE FROM project_members",
                )
            )
        )
        connection.commit.assert_not_called()

    def test_owner_sees_add_and_remove_controls(self):
        self.select_user(1)
        connection = self.member_page_connection("owner")
        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.get(self.members_url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Add member", response.data)
        self.assertIn(b"Remove member", response.data)
        self.assertNotIn(b"Reset demo memberships", response.data)
        self.assertNotIn(b"Leave project", response.data)

    def test_collaborator_and_viewer_can_leave_but_not_manage(self):
        for role in ("collaborator", "viewer"):
            with self.subTest(role=role):
                self.select_user(11)
                connection = self.member_page_connection(role)
                with patch(
                    "momentum.routes.project_members.get_db", return_value=connection
                ):
                    response = self.client.get(self.members_url)
                self.assertEqual(response.status_code, 200)
                self.assertNotIn(b"Add member", response.data)
                self.assertNotIn(b"Remove member", response.data)
                self.assertNotIn(b"Reset demo memberships", response.data)
                self.assertIn(b"Leave project", response.data)

    def test_owner_adds_member_using_lowercase_enum_role(self):
        self.select_user(1)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = (
            (101, "Shared project"),
            (2, "available"),
            (101,),
        )
        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(
                f"{self.members_url}/add",
                data={"user_id": "2", "role": "viewer"},
            )
        self.assertEqual(response.status_code, 302)
        insert_call = next(
            call
            for call in cursor.execute.call_args_list
            if "INSERT INTO project_members" in call.args[0]
        )
        insert_query, values = insert_call.args
        self.assertIn("INSERT INTO project_members", insert_query)
        self.assertEqual(values, (101, 2, "viewer"))
        connection.commit.assert_called_once()

    def test_collaborator_and_viewer_direct_add_requests_are_403(self):
        for user_id, role in ((11, "collaborator"), (26, "viewer")):
            with self.subTest(role=role):
                self.select_user(user_id)
                connection = MagicMock()
                cursor = connection.cursor.return_value.__enter__.return_value
                cursor.fetchone.return_value = None
                with patch(
                    "momentum.routes.project_members.get_db", return_value=connection
                ):
                    response = self.client.post(
                        f"{self.members_url}/add",
                        data={"user_id": "2", "role": "collaborator"},
                    )
                self.assertEqual(response.status_code, 403)
                self.assertEqual(cursor.execute.call_count, 1)
                self.assert_no_membership_write(cursor, connection)

    def test_non_owner_is_denied_before_invalid_add_data_is_processed(self):
        self.select_user(11)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = None
        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(
                f"{self.members_url}/add",
                data={"user_id": "invalid", "role": "owner"},
            )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(cursor.execute.call_count, 1)
        self.assert_no_membership_write(cursor, connection)

    def test_collaborator_and_viewer_direct_remove_of_other_member_is_403(self):
        for user_id, role in ((11, "collaborator"), (26, "viewer")):
            with self.subTest(role=role):
                self.select_user(user_id)
                connection = MagicMock()
                cursor = connection.cursor.return_value.__enter__.return_value
                cursor.fetchone.return_value = (role,)
                with patch(
                    "momentum.routes.project_members.get_db", return_value=connection
                ):
                    response = self.client.post(f"{self.members_url}/2/remove")
                self.assertEqual(response.status_code, 403)
                self.assertEqual(cursor.execute.call_count, 1)
                self.assert_no_membership_write(cursor, connection)

    def test_collaborator_and_viewer_can_leave(self):
        for user_id, role in ((11, "collaborator"), (26, "viewer")):
            with self.subTest(role=role):
                self.select_user(user_id)
                connection = MagicMock()
                cursor = connection.cursor.return_value.__enter__.return_value
                cursor.fetchone.side_effect = ((role,), (role, role))
                with patch(
                    "momentum.routes.project_members.get_db", return_value=connection
                ):
                    response = self.client.post(f"{self.members_url}/{user_id}/remove")
                self.assertEqual(response.status_code, 302)
                self.assertIn("/projects", response.headers["Location"])
                self.assertIn(
                    "DELETE FROM project_members",
                    " ".join(call.args[0] for call in cursor.execute.call_args_list),
                )
                connection.commit.assert_called_once()

    def test_owner_can_remove_a_collaborator(self):
        self.select_user(1)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = (("owner",), ("collaborator", "collaborator"))
        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(f"{self.members_url}/11/remove")
        self.assertEqual(response.status_code, 302)
        self.assertIn(
            "DELETE FROM project_members",
            " ".join(call.args[0] for call in cursor.execute.call_args_list),
        )
        connection.commit.assert_called_once()

    def test_owner_cannot_leave_without_transferring_ownership(self):
        self.select_user(1)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = (("owner",), ("owner", "owner"))
        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(f"{self.members_url}/1/remove")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(cursor.execute.call_count, 1)
        connection.commit.assert_not_called()

    def test_controls_follow_live_role_after_ownership_transfer(self):
        self.select_user(1)
        former_owner_connection = self.member_page_connection("collaborator")
        with patch(
            "momentum.routes.project_members.get_db",
            return_value=former_owner_connection,
        ):
            former_owner_response = self.client.get(self.members_url)
        self.assertNotIn(b"Add member", former_owner_response.data)
        self.assertNotIn(b"Remove member", former_owner_response.data)

        self.select_user(11)
        new_owner_connection = self.member_page_connection("owner")
        with patch(
            "momentum.routes.project_members.get_db",
            return_value=new_owner_connection,
        ):
            new_owner_response = self.client.get(self.members_url)
        self.assertIn(b"Add member", new_owner_response.data)
        self.assertIn(b"Remove member", new_owner_response.data)

    def test_non_member_is_denied_by_the_canonical_members_route(self):
        self.select_user(2)
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = None
        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.get(self.members_url)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(cursor.execute.call_count, 1)

    def test_anonymous_user_is_redirected_to_real_login(self):
        response = self.client.get(self.members_url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"],
            f"/login?next={self.members_url}",
        )

    def test_normal_login_session_works_with_membership_controls(self):
        app = create_app(
            {
                "TESTING": False,
                "DEBUG": False,
                "SECRET_KEY": "test",
            }
        )
        client = app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = 1
            session["username"] = "demo_user_01"
        connection = self.member_page_connection("owner")
        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = client.get(self.members_url)

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Add member", response.data)
        self.assertNotIn(b"Development identity selector", response.data)
        self.assertNotIn(b"Reset demo memberships", response.data)

    def test_old_demo_routes_are_not_registered(self):
        self.assertEqual(self.client.get("/scrum-49").status_code, 404)
        self.assertEqual(self.client.get("/scrum-63").status_code, 404)
        self.assertEqual(self.client.post("/scrum-63/reset").status_code, 404)


if __name__ == "__main__":
    unittest.main()
