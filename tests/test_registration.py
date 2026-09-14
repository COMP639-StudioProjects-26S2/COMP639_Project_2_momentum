import unittest
from unittest.mock import MagicMock, patch

from werkzeug.security import check_password_hash

from momentum import create_app


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        self.valid_form = {
            "username": "samuel",
            "email": "samuel@example.com",
            "password": "ValidPass1",
            "confirm_password": "ValidPass1",
            "first_name": "Samuel",
            "last_name": "Ye",
        }

    def test_homepage_offers_registration(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Register as a user", response.data)

    def test_registration_form_renders(self):
        response = self.client.get("/register")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Confirm password", response.data)

    def test_password_mismatch_is_rejected_without_database_access(self):
        form = self.valid_form | {"confirm_password": "Different1"}
        with patch("momentum.routes.auth.get_db") as get_db:
            response = self.client.post("/register", data=form)
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"passwords do not match", response.data)
        get_db.assert_not_called()

    def test_weak_password_is_rejected_without_database_access(self):
        form = self.valid_form | {"password": "password", "confirm_password": "password"}
        with patch("momentum.routes.auth.get_db") as get_db:
            response = self.client.post("/register", data=form)
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"at least 8 characters", response.data)
        get_db.assert_not_called()

    def test_valid_registration_hashes_password_and_commits(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        with patch("momentum.routes.auth.get_db", return_value=connection):
            response = self.client.post("/register", data=self.valid_form)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/")
        connection.commit.assert_called_once()
        query, values = cursor.execute.call_args.args
        self.assertIn("INSERT INTO users", query)
        self.assertNotEqual(values[2], self.valid_form["password"])
        self.assertTrue(check_password_hash(values[2], self.valid_form["password"]))

    def test_duplicate_username_or_email_is_rejected(self):
        from psycopg2 import IntegrityError

        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value.execute.side_effect = IntegrityError()
        with patch("momentum.routes.auth.get_db", return_value=connection):
            response = self.client.post("/register", data=self.valid_form)

        self.assertEqual(response.status_code, 409)
        self.assertIn(b"already registered", response.data)
        connection.rollback.assert_called_once()


if __name__ == "__main__":
    unittest.main()
