"""Acceptance tests for CMP2-12 Free project-member limits."""

import unittest
from unittest.mock import MagicMock, patch

import psycopg2

from momentum import create_app


class FreeMemberLimitTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 1
            session["username"] = "owner"

    @staticmethod
    def connection():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def test_free_limit_failure_is_a_clear_conflict_and_rolls_back(self):
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [(8, "Alpha"), (2, "casey")]
        cursor.fetchall.return_value = [(3, "riley")]
        cursor.execute.side_effect = [None, None, psycopg2.DatabaseError(), None]

        with (
            patch("momentum.routes.project_members.get_db", return_value=connection),
            patch(
                "momentum.routes.project_members.member_limit_error_message",
                return_value=(
                    "You have reached the Free plan limit of five other project "
                    "members. Remove a member or cancel a pending invitation before "
                    "adding another one, or use a Trial/Premium plan."
                ),
            ),
        ):
            response = self.client.post(
                "/projects/8/members/add",
                data={"user_id": "2", "role": "collaborator"},
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn(
            b"You have reached the Free plan limit of five other project members.",
            response.data,
        )
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()

    def test_form_explains_the_free_member_limit(self):
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Alpha")
        cursor.fetchall.return_value = [(2, "casey")]

        with patch("momentum.routes.project_members.get_db", return_value=connection):
            response = self.client.get("/projects/8/members/add")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"up to five other members", response.data)
        self.assertIn(b"Trial and Premium", response.data)

    def test_invitation_write_failures_roll_back_without_leaking_database_details(self):
        for failing_statement in (
            "DELETE FROM project_member_opt_outs",
            "INSERT INTO project_members",
            "INSERT INTO project_member_grants",
        ):
            with self.subTest(statement=failing_statement):
                connection, cursor = self.connection()
                cursor.fetchone.side_effect = [(8, "Alpha"), (2, "casey"), (8,)]
                cursor.fetchall.return_value = [(3, "riley")]

                def execute(query, _parameters):
                    if failing_statement in query:
                        raise psycopg2.DatabaseError("private database details")

                cursor.execute.side_effect = execute
                with patch(
                    "momentum.routes.project_members.get_db", return_value=connection
                ):
                    response = self.client.post(
                        "/projects/8/members/add",
                        data={"user_id": "2", "role": "collaborator"},
                    )
                self.assertEqual(response.status_code, 409)
                self.assertNotIn(b"private database details", response.data)
                connection.rollback.assert_called_once()
                connection.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
