"""Focused acceptance tests for SCRUM-45 project cover images."""

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from momentum import create_app
from momentum.routes.projects import _validate_project_cover
from werkzeug.datastructures import FileStorage


class ProjectCoverImageTests(unittest.TestCase):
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

    def test_anonymous_upload_is_redirected_to_login(self):
        response = self.client.post("/projects/8/cover-image")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"],
            "/login?next=/projects/8/cover-image",
        )

    def test_owner_sees_upload_control_when_project_has_no_cover(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (8, "Private project", "owner", None, None)

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/8")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Add a project cover image", response.data)
        self.assertIn(b'accept="image/jpeg,image/png,image/webp"', response.data)
        self.assertIn(b'action="/projects/8/cover-image"', response.data)
        self.assertIn(b'enctype="multipart/form-data"', response.data)

    def test_collaborator_and_viewer_see_cover_but_not_upload_control(self):
        self.log_in()

        for role in ("collaborator", "viewer"):
            with self.subTest(role=role):
                connection, cursor = self.connection()
                cursor.fetchone.return_value = (
                    8,
                    "Private project",
                    role,
                    None,
                    "current-cover.png",
                )
                with patch(
                    "momentum.routes.projects.get_db", return_value=connection
                ):
                    response = self.client.get("/projects/8")

                self.assertEqual(response.status_code, 200)
                self.assertIn(b'src="/projects/8/cover-image"', response.data)
                self.assertNotIn(b"Upload cover image", response.data)

    def test_jpeg_png_and_webp_uploads_are_saved_and_committed(self):
        self.log_in()
        supported_images = (
            ("cover.jpg", b"\xff\xd8\xffvalid-jpeg-content", ".jpg"),
            ("cover.png", b"\x89PNG\r\n\x1a\nvalid-png-content", ".png"),
            ("cover.webp", b"RIFF1234WEBPvalid-webp-content", ".webp"),
        )

        for original_name, image_bytes, expected_extension in supported_images:
            with self.subTest(original_name=original_name):
                connection, cursor = self.connection()
                cursor.fetchone.return_value = (8, "Private project", None)

                with patch(
                    "momentum.routes.projects.get_db", return_value=connection
                ):
                    response = self.client.post(
                        "/projects/8/cover-image",
                        data={
                            "cover_image": (io.BytesIO(image_bytes), original_name),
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
                stored_filename = update_call.args[1][0]
                self.assertTrue(stored_filename.endswith(expected_extension))
                self.assertEqual(update_call.args[1][1], 8)
                self.assertEqual(
                    (Path(self.uploads.name) / stored_filename).read_bytes(),
                    image_bytes,
                )
                connection.commit.assert_called_once()
                response.close()

    def test_unsupported_file_is_rejected_without_being_saved(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [
            (8, "Private project", None),
            (8, "Private project", "owner", None, None),
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/cover-image",
                data={
                    "cover_image": (io.BytesIO(b"not-an-image"), "cover.txt"),
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"valid JPEG, PNG, or WebP", response.data)
        self.assertEqual(list(Path(self.uploads.name).iterdir()), [])
        self.assertFalse(
            any("UPDATE projects" in call.args[0] for call in cursor.execute.call_args_list)
        )
        connection.commit.assert_not_called()
        response.close()

    def test_image_larger_than_five_mb_is_rejected(self):
        oversized_image = b"\x89PNG\r\n\x1a\n" + b"x" * (5 * 1024 * 1024)
        upload = FileStorage(stream=io.BytesIO(oversized_image), filename="large.png")

        with self.app.app_context():
            data, extension, errors = _validate_project_cover(upload)

        self.assertIsNone(data)
        self.assertIsNone(extension)
        self.assertEqual(errors, ["Project cover image must be 5 MB or smaller."])
        self.assertEqual(list(Path(self.uploads.name).iterdir()), [])

    def test_collaborator_viewer_and_non_member_direct_uploads_are_denied(self):
        for user_id in (11, 26, 99):
            with self.subTest(user_id=user_id):
                self.log_in(user_id=user_id)
                connection, cursor = self.connection()
                cursor.fetchone.return_value = None

                with patch(
                    "momentum.routes.projects.get_db", return_value=connection
                ):
                    response = self.client.post(
                        "/projects/8/cover-image",
                        data={
                            "cover_image": (
                                io.BytesIO(b"\x89PNG\r\n\x1a\nvalid"),
                                "cover.png",
                            ),
                        },
                        content_type="multipart/form-data",
                    )

                self.assertEqual(response.status_code, 403)
                self.assertFalse(
                    any(
                        "UPDATE projects" in call.args[0]
                        for call in cursor.execute.call_args_list
                    )
                )
                connection.commit.assert_not_called()
                response.close()

    def test_current_member_can_receive_stored_cover_image(self):
        self.log_in()
        filename = "stored-cover.png"
        image_bytes = b"\x89PNG\r\n\x1a\nserved-project-cover"
        (Path(self.uploads.name) / filename).write_bytes(image_bytes)
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (
            8,
            "Private project",
            "viewer",
            None,
            filename,
        )

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/8/cover-image")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, image_bytes)
        response.close()

    def test_non_member_cannot_receive_project_cover_image(self):
        self.log_in(user_id=99)
        connection, cursor = self.connection()
        cursor.fetchone.return_value = None

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects/8/cover-image")

        self.assertEqual(response.status_code, 404)

    def test_existing_cover_is_not_overwritten_by_scrum_45(self):
        self.log_in()
        filename = "existing.png"
        existing_file = Path(self.uploads.name) / filename
        existing_file.write_bytes(b"existing-image")
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [
            (8, "Private project", filename),
            (8, "Private project", "owner", None, filename),
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.post(
                "/projects/8/cover-image",
                data={
                    "cover_image": (
                        io.BytesIO(b"\x89PNG\r\n\x1a\nreplacement"),
                        "replacement.png",
                    ),
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn(b"already has a cover image", response.data)
        self.assertEqual(existing_file.read_bytes(), b"existing-image")
        connection.commit.assert_not_called()
        response.close()

    def test_project_list_displays_cover_for_every_authorised_role(self):
        self.log_in()
        connection, cursor = self.connection()
        cursor.fetchall.return_value = [
            (8, "Owned project", "owner", "owned.png"),
            (9, "Shared project", "collaborator", "shared.webp"),
            (10, "View-only project", "viewer", "view.jpg"),
        ]

        with patch("momentum.routes.projects.get_db", return_value=connection):
            response = self.client.get("/projects")

        self.assertEqual(response.status_code, 200)
        for project_id in (8, 9, 10):
            self.assertIn(
                f'src="/projects/{project_id}/cover-image"'.encode(),
                response.data,
            )


if __name__ == "__main__":
    unittest.main()
