"""Focused tests for SCRUM-39 profile viewing and updates."""

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from momentum import create_app


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.uploads = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test",
                "PROFILE_IMAGE_UPLOAD_DIR": self.uploads.name,
            }
        )
        self.client = self.app.test_client()
        self.profile_row = (
            7,
            "samuel",
            "samuel@example.com",
            "Samuel",
            "Ye",
            "Current profile description",
            None,
        )

    def tearDown(self):
        self.uploads.cleanup()

    def log_in(self):
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "samuel"

    @staticmethod
    def connection():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get("/profile")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login?next=/profile")

    def test_profile_displays_all_current_account_fields(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = self.profile_row

        with patch("momentum.routes.profile.get_db", return_value=connection):
            response = self.client.get("/profile")

        self.assertEqual(response.status_code, 200)
        for value in (
            b"samuel",
            b"samuel@example.com",
            b"Samuel",
            b"Ye",
            b"Current profile description",
        ):
            self.assertIn(value, response.data)

    def test_new_profile_shows_blank_optional_fields_and_no_image(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (
            7,
            "samuel",
            "samuel@example.com",
            None,
            None,
            None,
            None,
        )

        with patch("momentum.routes.profile.get_db", return_value=connection):
            response = self.client.get("/profile")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'aria-label="No profile image"', response.data)
        self.assertIn(b'id="first_name" name="first_name" maxlength="100" value=""', response.data)
        self.assertIn(b'id="last_name" name="last_name" maxlength="100" value=""', response.data)
        self.assertIn(b'<textarea class="form-control" id="description" name="description" rows="5"></textarea>', response.data)

    def test_valid_text_updates_are_committed(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [self.profile_row, None]

        with patch("momentum.routes.profile.get_db", return_value=connection):
            response = self.client.post(
                "/profile",
                data={
                    "email": "updated@example.com",
                    "first_name": "Updated",
                    "last_name": "Person",
                    "description": "Updated description",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/profile")
        update_call = next(
            call for call in cursor.execute.call_args_list if "UPDATE users" in call.args[0]
        )
        self.assertEqual(
            update_call.args[1],
            (
                "updated@example.com",
                "Updated",
                "Person",
                "Updated description",
                None,
                7,
            ),
        )
        connection.commit.assert_called_once()

    def test_duplicate_email_is_rejected_without_update(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [self.profile_row, (99,)]

        with patch("momentum.routes.profile.get_db", return_value=connection):
            response = self.client.post(
                "/profile",
                data={
                    "email": "used@example.com",
                    "first_name": "Samuel",
                    "last_name": "Ye",
                    "description": "Unchanged",
                },
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn(b"email address is already in use", response.data)
        self.assertFalse(
            any("UPDATE users" in call.args[0] for call in cursor.execute.call_args_list)
        )
        connection.commit.assert_not_called()

    def test_valid_image_replaces_previous_file(self):
        self.log_in()
        old_filename = "old-profile.png"
        old_file = Path(self.uploads.name) / old_filename
        old_file.write_bytes(b"old")
        row_with_image = self.profile_row[:-1] + (old_filename,)
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [row_with_image, None]

        with patch("momentum.routes.profile.get_db", return_value=connection):
            response = self.client.post(
                "/profile",
                data={
                    "email": "samuel@example.com",
                    "first_name": "Samuel",
                    "last_name": "Ye",
                    "description": "Current profile description",
                    "profile_image": (
                        io.BytesIO(b"\x89PNG\r\n\x1a\nvalid-image-content"),
                        "avatar.png",
                    ),
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 302)
        update_call = next(
            call for call in cursor.execute.call_args_list if "UPDATE users" in call.args[0]
        )
        new_filename = update_call.args[1][4]
        self.assertTrue(new_filename.endswith(".png"))
        self.assertTrue((Path(self.uploads.name) / new_filename).exists())
        self.assertFalse(old_file.exists())
        connection.commit.assert_called_once()

    def test_invalid_image_does_not_change_profile(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [self.profile_row, None]

        with patch("momentum.routes.profile.get_db", return_value=connection):
            response = self.client.post(
                "/profile",
                data={
                    "email": "samuel@example.com",
                    "first_name": "Samuel",
                    "last_name": "Ye",
                    "description": "Current profile description",
                    "profile_image": (io.BytesIO(b"not-an-image"), "avatar.png"),
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"valid JPEG, PNG, or WebP", response.data)
        self.assertFalse(
            any("UPDATE users" in call.args[0] for call in cursor.execute.call_args_list)
        )
        connection.commit.assert_not_called()

    def test_current_image_can_be_served(self):
        self.log_in()
        filename = "profile.png"
        image_bytes = b"\x89PNG\r\n\x1a\nserved-image"
        (Path(self.uploads.name) / filename).write_bytes(image_bytes)
        connection, cursor = self.connection()
        cursor.fetchone.return_value = self.profile_row[:-1] + (filename,)

        with patch("momentum.routes.profile.get_db", return_value=connection):
            response = self.client.get("/profile/image")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, image_bytes)
        response.close()

    def test_current_image_is_shown_in_account_header(self):
        self.log_in()
        filename = "profile.png"
        connection, cursor = self.connection()
        cursor.fetchone.return_value = self.profile_row[:-1] + (filename,)

        with patch("momentum.routes.profile.get_db", return_value=connection):
            response = self.client.get("/profile")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'class="user-avatar" src="/profile/image"', response.data)
        self.assertNotIn(b'class="user-avatar" aria-hidden="true">S</span>', response.data)

    def test_current_image_can_be_deleted(self):
        self.log_in()
        filename = "profile.png"
        image_file = Path(self.uploads.name) / filename
        image_file.write_bytes(b"image")
        connection, cursor = self.connection()
        cursor.fetchone.return_value = self.profile_row[:-1] + (filename,)

        with patch("momentum.routes.profile.get_db", return_value=connection):
            response = self.client.post("/profile/image/delete")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/profile")
        update_call = next(
            call for call in cursor.execute.call_args_list if "UPDATE users" in call.args[0]
        )
        self.assertEqual(update_call.args[1], (7,))
        self.assertFalse(image_file.exists())
        connection.commit.assert_called_once()
        with self.client.session_transaction() as session:
            self.assertFalse(session["has_profile_image"])

    def test_profile_timezone_is_saved_in_profile_and_session(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [self.profile_row, None]
        with patch("momentum.routes.profile.get_db", return_value=connection):
            response = self.client.post(
                "/profile",
                data={"email": "samuel@example.com", "first_name": "Samuel",
                      "last_name": "Ye", "description": "", "timezone": "Europe/London"},
            )
        self.assertEqual(response.status_code, 302)
        timezone_call = next(call for call in cursor.execute.call_args_list if "SET timezone" in call.args[0])
        self.assertEqual(timezone_call.args[1], ("Europe/London", 7))
        with self.client.session_transaction() as session:
            self.assertEqual(session["timezone"], "Europe/London")


if __name__ == "__main__":
    unittest.main()
