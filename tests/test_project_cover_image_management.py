"""Focused acceptance tests for SCRUM-46 cover replacement and removal."""

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from momentum import create_app


class ProjectCoverImageManagementTests(unittest.TestCase):
    def setUp(self):
        self.uploads = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test",
                "PROJECT_COVER_IMAGE_UPLOAD_DIR": self.uploads.name,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.uploads.cleanup()

    def log_in(self, user_id=7):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "project.user"

    @staticmethod
    def connection():
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        return connection, cursor

    def test_owner_sees_replace_remove_and_confirmation_controls(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (
            8,
            "Private project",
            "owner",
            None,
            "current.png",
        )

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/8")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Manage cover", response.data)
        self.assertIn(b'action="/projects/8/cover-image/replace"', response.data)
        self.assertIn(b"Replace cover image", response.data)
        self.assertIn(b'action="/projects/8/cover-image/remove"', response.data)
        self.assertIn(b'name="confirm_remove" value="yes"', response.data)
        self.assertIn(b"window.confirm", response.data)
        self.assertIn(b"Remove cover image", response.data)

    def test_collaborator_and_viewer_do_not_see_management_controls(self):
        self.log_in()

        for role in ("collaborator", "viewer"):
            with self.subTest(role=role):
                connection, cursor = self.connection()
                cursor.fetchone.return_value = (
                    8,
                    "Private project",
                    role,
                    None,
                    "current.png",
                )
                with patch(
                    "momentum.routes.projects.get_db", return_value=connection
                ):
                    response = self.client.get("/projects/8")

                self.assertEqual(response.status_code, 200)
                self.assertIn(b'src="/projects/8/cover-image"', response.data)
                self.assertNotIn(b"Manage cover", response.data)
                self.assertNotIn(b"Replace cover image", response.data)
                self.assertNotIn(b"Remove cover image", response.data)

    def test_anonymous_replace_and_remove_are_redirected_to_login(self):
        for action in ("replace", "remove"):
            with self.subTest(action=action):
                response = self.client.post(
                    f"/projects/8/cover-image/{action}",
                )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(
                    response.headers["Location"],
                    f"/login?next=/projects/8/cover-image/{action}",
                )

    def test_valid_replacement_commits_new_file_then_removes_old_file(self):
        self.log_in()
        old_filename = "old-cover.png"
        old_file = Path(self.uploads.name) / old_filename
        old_file.write_bytes(b"old-cover-content")
        new_image_bytes = b"\x89PNG\r\n\x1a\nnew-cover-content"
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Private project", old_filename)

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/cover-image/replace",
                data={
                    "cover_image": (
                        io.BytesIO(new_image_bytes),
                        "replacement.png",
                    ),
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/projects/8")
        update_call = next(
            call
            for call in cursor.execute.call_args_list
            if "UPDATE projects" in call.args[0]
        )
        new_filename = update_call.args[1][0]
        self.assertTrue(new_filename.endswith(".png"))
        self.assertEqual(update_call.args[1][1], 8)
        self.assertEqual(
            (Path(self.uploads.name) / new_filename).read_bytes(),
            new_image_bytes,
        )
        self.assertFalse(old_file.exists())
        connection.commit.assert_called_once()
        response.close()

    def test_invalid_replacement_preserves_existing_cover(self):
        self.log_in()
        old_filename = "old-cover.png"
        old_file = Path(self.uploads.name) / old_filename
        old_file.write_bytes(b"old-cover-content")
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [
            (8, "Private project", old_filename),
            (8, "Private project", "owner", None, old_filename),
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/cover-image/replace",
                data={
                    "cover_image": (io.BytesIO(b"not-an-image"), "invalid.txt"),
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"valid JPEG, PNG, or WebP", response.data)
        self.assertEqual(old_file.read_bytes(), b"old-cover-content")
        self.assertFalse(
            any("UPDATE projects" in call.args[0] for call in cursor.execute.call_args_list)
        )
        connection.commit.assert_not_called()
        response.close()

    def test_non_owner_direct_replace_and_remove_requests_are_denied(self):
        for user_id in (11, 26, 99):
            for action in ("replace", "remove"):
                with self.subTest(user_id=user_id, action=action):
                    self.log_in(user_id=user_id)
                    connection, cursor = self.connection()
                    cursor.fetchone.return_value = None

                    with patch(
                        "momentum.routes.projects.get_db", return_value=connection
                    ):
                        response = self.client.post(
                            f"/projects/8/cover-image/{action}",
                        )

                    self.assertEqual(response.status_code, 403)
                    self.assertFalse(
                        any(
                            "UPDATE projects" in call.args[0]
                            for call in cursor.execute.call_args_list
                        )
                    )
                    connection.commit.assert_not_called()

    def test_confirmed_removal_clears_database_and_deletes_file(self):
        self.log_in()
        old_filename = "remove-me.webp"
        old_file = Path(self.uploads.name) / old_filename
        old_file.write_bytes(b"old-cover-content")
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Private project", old_filename)

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/cover-image/remove",
                data={"confirm_remove": "yes"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/projects/8")
        update_call = next(
            call
            for call in cursor.execute.call_args_list
            if "UPDATE projects" in call.args[0]
        )
        self.assertIn("SET cover_image_path = NULL", update_call.args[0])
        self.assertEqual(update_call.args[1], (8,))
        connection.commit.assert_called_once()
        self.assertFalse(old_file.exists())

    def test_removal_without_confirmation_preserves_existing_cover(self):
        self.log_in()
        old_filename = "keep-me.jpg"
        old_file = Path(self.uploads.name) / old_filename
        old_file.write_bytes(b"old-cover-content")
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [
            (8, "Private project", old_filename),
            (8, "Private project", "owner", None, old_filename),
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post("/projects/8/cover-image/remove")

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Confirm that you want to permanently remove", response.data)
        self.assertEqual(old_file.read_bytes(), b"old-cover-content")
        self.assertFalse(
            any("UPDATE projects" in call.args[0] for call in cursor.execute.call_args_list)
        )
        connection.commit.assert_not_called()

    def test_project_without_cover_uses_normal_no_image_presentation(self):
        self.log_in()
        detail_connection, detail_cursor = self.connection()
        detail_cursor.fetchone.return_value = (
            8,
            "Private project",
            "owner",
            None,
            None,
        )
        with patch(
            "momentum.routes.projects.get_db", return_value=detail_connection
        ):
            detail_response = self.client.get("/projects/8")

        list_connection, list_cursor = self.connection()
        list_cursor.fetchall.return_value = [
            (8, "Private project", "owner", None),
        ]
        with patch("momentum.routes.projects.get_db", return_value=list_connection):
            list_response = self.client.get("/projects")

        self.assertEqual(detail_response.status_code, 200)
        self.assertEqual(list_response.status_code, 200)
        self.assertIn(b'aria-label="No cover image"', detail_response.data)
        self.assertIn(b'aria-label="No cover image"', list_response.data)
        self.assertIn(b"Add a project cover image", detail_response.data)
        self.assertNotIn(b"Manage cover", detail_response.data)


if __name__ == "__main__":
    unittest.main()
