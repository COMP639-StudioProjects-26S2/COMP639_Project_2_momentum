"""Automated tests for US12 project deletion."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from momentum import create_app


class DeleteProjectTests(unittest.TestCase):
    def setUp(self):
        """Create an isolated Flask app and temporary cover-image folder."""
        self.cover_images = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test",
                "PROJECT_COVER_IMAGE_UPLOAD_DIR": self.cover_images.name,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        """Remove files created by each test."""
        self.cover_images.cleanup()

    def sign_in(self, user_id=7):
        """Create the same login session used by the real application."""
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["username"] = "project.owner"

    @staticmethod
    def connection():
        """Return a mock database connection and cursor."""
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        return connection, cursor

    def test_owner_is_asked_to_confirm_permanent_deletion(self):
        """AC1: An eligible Owner sees a permanent-deletion confirmation."""
        self.sign_in()
        connection, cursor = self.connection()

        # First result: owner_project(); second result: no time entries exist.
        cursor.fetchone.side_effect = [
            (8, "Unused project", None),
            (False,),
        ]

        with patch(
            "momentum.routes.projects.get_db",
            return_value=connection,
        ):
            response = self.client.get("/projects/8/delete")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Delete Unused project?", response.data)
        self.assertIn(b"This deletion is permanent", response.data)
        self.assertIn(b"Permanently delete project", response.data)
        self.assertIn(b'name="confirm_delete" value="yes"', response.data)

        # Opening the confirmation page must not change the database.
        connection.commit.assert_not_called()
        self.assertFalse(
            any(
                "DELETE FROM projects" in call.args[0]
                for call in cursor.execute.call_args_list
            )
        )

    def test_confirmed_eligible_project_is_deleted_with_cover(self):
        """AC2: Confirmation deletes the project, memberships and cover file."""
        self.sign_in()
        connection, cursor = self.connection()

        cover_filename = "unused-project.png"
        cover_file = Path(self.cover_images.name) / cover_filename
        cover_file.write_bytes(b"project-cover")

        # owner_project(), time-entry check, DELETE ... RETURNING
        cursor.fetchone.side_effect = [
            (8, "Unused project", cover_filename),
            (False,),
            (8,),
        ]

        with patch(
            "momentum.routes.projects.get_db",
            return_value=connection,
        ):
            response = self.client.post(
                "/projects/8/delete",
                data={"confirm_delete": "yes"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertIn(
            response.headers["Location"],
            ("/projects", "/projects/"),
        )

        delete_call = next(
            call
            for call in cursor.execute.call_args_list
            if "DELETE FROM projects" in call.args[0]
        )
        self.assertEqual(delete_call.args[1], (8,))

        # The database transaction was saved.
        connection.commit.assert_called_once()

        # The associated physical cover image was also removed.
        self.assertFalse(cover_file.exists())

    def test_cancelled_confirmation_changes_nothing(self):
        """AC4: Cancelling deletion leaves the project unchanged."""
        self.sign_in()
        connection, cursor = self.connection()
        cursor.fetchone.side_effect = [
            (8, "Keep this project", None),
            (False,),
        ]

        with patch(
            "momentum.routes.projects.get_db",
            return_value=connection,
        ):
            # No confirm_delete=yes means deletion was not confirmed.
            response = self.client.post(
                "/projects/8/delete",
                data={},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/projects/8")

        connection.commit.assert_not_called()
        self.assertFalse(
            any(
                "DELETE FROM projects" in call.args[0]
                for call in cursor.execute.call_args_list
            )
        )

    def test_project_with_time_entries_cannot_be_deleted(self):
        """AC5: Any tracked time makes the project ineligible for deletion."""
        self.sign_in()
        connection, cursor = self.connection()

        # The project is owned by this user, but it has at least one entry.
        cursor.fetchone.side_effect = [
            (8, "Active project", None),
            (True,),
        ]

        with patch(
            "momentum.routes.projects.get_db",
            return_value=connection,
        ):
            response = self.client.post(
                "/projects/8/delete",
                data={"confirm_delete": "yes"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/projects/8")

        connection.commit.assert_not_called()
        self.assertFalse(
            any(
                "DELETE FROM projects" in call.args[0]
                for call in cursor.execute.call_args_list
            )
        )

        # Confirm that the user was given the required explanation.
        with self.client.session_transaction() as session:
            self.assertIn(
                (
                    "warning",
                    "Projects containing tracked time cannot be deleted.",
                ),
                session["_flashes"],
            )

    def test_non_owner_direct_delete_requests_are_denied(self):
        """AC6: Collaborators, Viewers and non-members cannot bypass the UI."""
        self.sign_in(user_id=11)

        for method in ("GET", "POST"):
            with self.subTest(method=method):
                connection, cursor = self.connection()

                # owner_project() returns nothing because user 11 is not Owner.
                cursor.fetchone.return_value = None

                with patch(
                    "momentum.routes.projects.get_db",
                    return_value=connection,
                ):
                    if method == "GET":
                        response = self.client.get("/projects/8/delete")
                    else:
                        response = self.client.post(
                            "/projects/8/delete",
                            data={"confirm_delete": "yes"},
                        )

                self.assertEqual(response.status_code, 403)
                connection.commit.assert_not_called()
                self.assertFalse(
                    any(
                        "DELETE FROM projects" in call.args[0]
                        for call in cursor.execute.call_args_list
                    )
                )

    def test_delete_button_is_visible_only_to_owner(self):
        """AC6: Only the Owner sees the Delete Project button."""
        self.sign_in()

        for role, should_see_button in (
            ("owner", True),
            ("collaborator", False),
            ("viewer", False),
        ):
            with self.subTest(role=role):
                connection, cursor = self.connection()

                # accessible_project() result followed by an empty entry list.
                cursor.fetchone.return_value = (
                    8,
                    "Role test project",
                    role,
                    None,
                )
                cursor.fetchall.return_value = []

                with patch(
                    "momentum.routes.projects.get_db",
                    return_value=connection,
                ):
                    response = self.client.get("/projects/8")

                self.assertEqual(response.status_code, 200)

                if should_see_button:
                    self.assertIn(b"Delete Project", response.data)
                    self.assertIn(b"/projects/8/delete", response.data)
                else:
                    self.assertNotIn(b"Delete Project", response.data)
                    self.assertNotIn(b"/projects/8/delete", response.data)

    def test_deleted_project_disappears_and_old_url_is_unavailable(self):
        """AC3: Former members cannot list or access a deleted project."""
        self.sign_in()

        # Connection used by the deletion request.
        delete_connection, delete_cursor = self.connection()
        delete_cursor.fetchone.side_effect = [
            (8, "Former project", None),
            (False,),
            (8,),
        ]

        # Connection used when viewing the project list after deletion.
        list_connection, list_cursor = self.connection()
        list_cursor.fetchall.return_value = []

        # Connection used when attempting to open the old project URL.
        detail_connection, detail_cursor = self.connection()
        detail_cursor.fetchone.return_value = None

        with patch(
            "momentum.routes.projects.get_db",
            side_effect=[
                delete_connection,
                list_connection,
                detail_connection,
            ],
        ):
            delete_response = self.client.post(
                "/projects/8/delete",
                data={"confirm_delete": "yes"},
            )
            self.assertEqual(delete_response.status_code, 302)

            # Remove the success flash so its project name does not affect
            # checking the project-list HTML.
            with self.client.session_transaction() as session:
                session.pop("_flashes", None)

            list_response = self.client.get("/projects")
            old_url_response = self.client.get("/projects/8")

        self.assertEqual(list_response.status_code, 200)
        self.assertNotIn(b"/projects/8", list_response.data)

        # This application uses 403 for a missing or inaccessible private project.
        self.assertEqual(old_url_response.status_code, 403)



if __name__ == "__main__":
    unittest.main()