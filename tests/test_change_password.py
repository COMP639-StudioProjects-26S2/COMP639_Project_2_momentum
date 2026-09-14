"""Focused tests for SCRUM-40 password changes."""

import unittest
from unittest.mock import MagicMock, patch

from werkzeug.security import check_password_hash, generate_password_hash

from momentum import create_app


class ChangePasswordTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        self.current_password = "CurrentPass1!"
        self.new_password = "NewSecure2!"
        self.current_hash = generate_password_hash(self.current_password)

    def log_in(self):
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "samuel"

    @staticmethod
    def connection(password_hash):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (password_hash,)
        return connection, cursor

    def valid_form(self):
        return {
            "current_password": self.current_password,
            "new_password": self.new_password,
            "confirm_password": self.new_password,
        }

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get("/change-password")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"],
            "/login?next=/change-password",
        )

    def test_signed_in_user_can_open_change_password_form(self):
        self.log_in()
        response = self.client.get("/change-password")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Current password", response.data)
        self.assertIn(b"Confirm new password", response.data)

    def test_wrong_current_password_is_rejected(self):
        self.log_in()
        connection, cursor = self.connection(self.current_hash)
        form = self.valid_form() | {"current_password": "WrongPass9!"}

        with patch("momentum.routes.auth.get_db", return_value=connection):
            response = self.client.post("/change-password", data=form)

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"current password is incorrect", response.data)
        self.assertFalse(
            any("UPDATE users" in call.args[0] for call in cursor.execute.call_args_list)
        )
        connection.commit.assert_not_called()

    def test_mismatched_new_passwords_are_rejected(self):
        self.log_in()
        connection, cursor = self.connection(self.current_hash)
        form = self.valid_form() | {"confirm_password": "DifferentPass3!"}

        with patch("momentum.routes.auth.get_db", return_value=connection):
            response = self.client.post("/change-password", data=form)

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"new passwords do not match", response.data)
        self.assertFalse(
            any("UPDATE users" in call.args[0] for call in cursor.execute.call_args_list)
        )
        connection.commit.assert_not_called()

    def test_current_password_cannot_be_reused(self):
        self.log_in()
        connection, cursor = self.connection(self.current_hash)
        form = self.valid_form() | {
            "new_password": self.current_password,
            "confirm_password": self.current_password,
        }

        with patch("momentum.routes.auth.get_db", return_value=connection):
            response = self.client.post("/change-password", data=form)

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"different from your current password", response.data)
        self.assertFalse(
            any("UPDATE users" in call.args[0] for call in cursor.execute.call_args_list)
        )
        connection.commit.assert_not_called()

    def test_weak_new_password_is_rejected(self):
        self.log_in()
        connection, cursor = self.connection(self.current_hash)
        form = self.valid_form() | {
            "new_password": "weak",
            "confirm_password": "weak",
        }

        with patch("momentum.routes.auth.get_db", return_value=connection):
            response = self.client.post("/change-password", data=form)

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"at least 8 characters", response.data)
        self.assertFalse(
            any("UPDATE users" in call.args[0] for call in cursor.execute.call_args_list)
        )
        connection.commit.assert_not_called()

    def test_valid_change_stores_a_new_password_hash(self):
        self.log_in()
        connection, cursor = self.connection(self.current_hash)

        with patch("momentum.routes.auth.get_db", return_value=connection):
            response = self.client.post("/change-password", data=self.valid_form())

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/profile")
        update_call = next(
            call for call in cursor.execute.call_args_list if "UPDATE users" in call.args[0]
        )
        new_hash, user_id = update_call.args[1]
        self.assertEqual(user_id, 7)
        self.assertTrue(check_password_hash(new_hash, self.new_password))
        self.assertFalse(check_password_hash(new_hash, self.current_password))
        connection.commit.assert_called_once()

    def test_old_login_fails_and_new_login_succeeds_after_change(self):
        self.log_in()
        change_connection, change_cursor = self.connection(self.current_hash)
        with patch("momentum.routes.auth.get_db", return_value=change_connection):
            change_response = self.client.post(
                "/change-password",
                data=self.valid_form(),
            )
        self.assertEqual(change_response.status_code, 302)
        update_call = next(
            call
            for call in change_cursor.execute.call_args_list
            if "UPDATE users" in call.args[0]
        )
        new_hash = update_call.args[1][0]

        with self.client.session_transaction() as session:
            session.clear()

        old_login_connection = MagicMock()
        old_cursor = old_login_connection.cursor.return_value.__enter__.return_value
        old_cursor.fetchone.return_value = (7, "samuel", new_hash)
        with patch(
            "momentum.routes.auth.get_db",
            return_value=old_login_connection,
        ):
            old_response = self.client.post(
                "/login",
                data={"username": "samuel", "password": self.current_password},
            )
        self.assertEqual(old_response.status_code, 401)

        new_login_connection = MagicMock()
        new_cursor = new_login_connection.cursor.return_value.__enter__.return_value
        new_cursor.fetchone.return_value = (7, "samuel", new_hash)
        with patch(
            "momentum.routes.auth.get_db",
            return_value=new_login_connection,
        ):
            new_response = self.client.post(
                "/login",
                data={"username": "samuel", "password": self.new_password},
            )
        self.assertEqual(new_response.status_code, 302)
        self.assertEqual(new_response.headers["Location"], "/projects/")


if __name__ == "__main__":
    unittest.main()
