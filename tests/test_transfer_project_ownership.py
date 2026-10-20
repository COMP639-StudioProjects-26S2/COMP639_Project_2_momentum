import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app


class TransferProjectOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()

    def log_in(self, user_id=1, username="owner"):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = username

    @staticmethod
    def connection():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def test_owner_sees_transfer_option_on_members_page(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Alpha", "owner", "Description")
        cursor.fetchall.return_value = [
            (1, "owner", "owner@example.com", "owner", None),
            (2, "casey", "casey@example.com", "collaborator", None),
        ]

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.get("/projects/8/members")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Transfer ownership", response.data)
        self.assertIn(b'href="/projects/8/transfer-ownership"', response.data)

    def test_owner_transfer_page_lists_members_and_non_members_and_confirms_role_change(
        self,
    ):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Alpha")
        cursor.fetchall.return_value = [
            (2, "casey", "casey@example.com", "collaborator"),
            (3, "riley", "riley@example.com", None),
        ]

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.get("/projects/8/transfer-ownership")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"casey", response.data)
        self.assertIn(b"riley", response.data)
        self.assertIn(
            b"give up the Owner role and become a Collaborator", response.data
        )

    def test_non_owner_does_not_see_transfer_option(self):
        self.log_in(user_id=2, username="casey")
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Alpha", "collaborator", "Description")
        cursor.fetchall.return_value = [
            (1, "owner", "owner@example.com", "owner", None),
            (2, "casey", "casey@example.com", "collaborator", None),
        ]

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.get("/projects/8/members")

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"Transfer ownership", response.data)
        self.assertEqual(cursor.fetchall.call_count, 1)

    def test_transfer_to_existing_member_updates_memberships_without_insert(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [
            ("Alpha", "owner"),
            (2, "casey"),
            (2,),
        ]

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/transfer-ownership",
                data={"user_id": "2"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/projects/8/members")
        connection.commit.assert_called_once()
        connection.rollback.assert_not_called()

        sql = "\n".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertIn("SET role = 'collaborator'", sql)
        self.assertIn("SET role = 'owner'", sql)
        self.assertNotIn("INSERT INTO project_members", sql)

    def test_transfer_to_non_member_adds_new_owner(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [
            ("Alpha", "owner"),
            (3, "riley"),
            None,
        ]

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/transfer-ownership",
                data={"user_id": "3"},
            )

        self.assertEqual(response.status_code, 302)
        connection.commit.assert_called_once()
        sql = "\n".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertIn("INSERT INTO project_members", sql)
        self.assertIn("VALUES (%s, %s, 'owner')", sql)

    def test_transfer_rejects_self_and_does_not_write(self):
        self.log_in(user_id=1)
        connection, cursor = self.connection()
        cursor.fetchone.return_value = ("Alpha", "owner")

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/transfer-ownership",
                data={"user_id": "1"},
            )

        self.assertEqual(response.status_code, 400)
        connection.commit.assert_not_called()
        connection.rollback.assert_called_once()
        sql = "\n".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertNotIn("UPDATE project_members", sql)

    def test_transfer_rejects_invalid_user_and_rolls_back(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [
            ("Alpha", "owner"),
            None,
        ]

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/transfer-ownership",
                data={"user_id": "99999"},
            )

        self.assertEqual(response.status_code, 400)
        connection.commit.assert_not_called()
        connection.rollback.assert_called_once()
        sql = "\n".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertNotIn("UPDATE project_members", sql)

    def test_non_owner_direct_transfer_is_denied(self):
        self.log_in(user_id=2, username="casey")
        connection, cursor = self.connection()
        cursor.fetchone.return_value = ("Alpha", "collaborator")

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/transfer-ownership",
                data={"user_id": "3"},
            )

        self.assertEqual(response.status_code, 403)
        connection.commit.assert_not_called()
        connection.rollback.assert_called_once()
        sql = "\n".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertNotIn("UPDATE project_members", sql)

    def test_non_owner_self_target_is_still_denied_as_non_owner(self):
        self.log_in(user_id=2, username="casey")
        connection, cursor = self.connection()
        cursor.fetchone.return_value = ("Alpha", "collaborator")

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/transfer-ownership",
                data={"user_id": "2"},
            )

        self.assertEqual(response.status_code, 403)
        connection.commit.assert_not_called()
        connection.rollback.assert_called_once()

    def test_transfer_only_changes_memberships_not_project_data_or_time_entries(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [
            ("Alpha", "owner"),
            (2, "casey"),
            (2,),
        ]

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/transfer-ownership",
                data={"user_id": "2"},
            )

        self.assertEqual(response.status_code, 302)
        statements = [
            " ".join(call.args[0].split()).upper()
            for call in cursor.execute.call_args_list
        ]
        write_statements = [
            statement
            for statement in statements
            if statement.startswith(("UPDATE ", "INSERT ", "DELETE "))
        ]
        self.assertTrue(write_statements)
        for statement in write_statements:
            self.assertIn("PROJECT_MEMBERS", statement)
            self.assertNotIn("TIME_ENTRIES", statement)
            self.assertNotIn("UPDATE PROJECTS", statement)

    def test_non_owner_cannot_open_transfer_form(self):
        self.log_in(user_id=2, username="casey")
        connection, cursor = self.connection()
        cursor.fetchone.return_value = None

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.get("/projects/8/transfer-ownership")

        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
