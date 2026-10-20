"""Regression checks for shared authentication and timezone behaviour."""

import unittest
from urllib.parse import parse_qs, urlsplit

from flask import Flask

from momentum.auth import login_required
from momentum.timezones import user_time_zone


class SharedAuthenticationTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = "test"
        self.app.add_url_rule(
            "/login", endpoint="auth.login", view_func=lambda: "login"
        )

        @self.app.route("/protected/<int:item_id>", methods=("GET", "POST"))
        @login_required
        def protected(item_id):
            return str(item_id)

        self.client = self.app.test_client()

    def test_anonymous_get_and_post_preserve_login_destination(self):
        for method in ("GET", "POST"):
            with self.subTest(method=method):
                response = self.client.open("/protected/42", method=method)
                self.assertEqual(response.status_code, 302)
                target = urlsplit(response.location)
                self.assertEqual(target.path, "/login")
                self.assertEqual(parse_qs(target.query), {"next": ["/protected/42"]})

    def test_authenticated_view_receives_route_arguments(self):
        with self.client.session_transaction() as session:
            session["user_id"] = 7
        response = self.client.get("/protected/42")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, b"42")

    def test_decorator_accepts_positional_arguments_and_preserves_metadata(self):
        @login_required
        def example(value):
            """Example protected view."""
            return value

        with self.app.test_request_context():
            from flask import session

            session["user_id"] = 7
            self.assertEqual(example(42), 42)
        self.assertEqual(example.__name__, "example")
        self.assertEqual(example.__doc__, "Example protected view.")


class SharedTimezoneTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = "test"

    def test_calculations_work_without_request_context(self):
        self.assertEqual(user_time_zone().key, "Pacific/Auckland")

    def test_valid_session_timezone_is_respected(self):
        with self.app.test_request_context():
            from flask import session

            session["timezone"] = "America/New_York"
            self.assertEqual(user_time_zone().key, "America/New_York")

    def test_invalid_session_timezone_falls_back_without_crashing(self):
        for value in ("Unknown/Timezone", "", None, 42, "../UTC"):
            with self.subTest(value=value), self.app.test_request_context():
                from flask import session

                session["timezone"] = value
                self.assertEqual(user_time_zone().key, "Pacific/Auckland")
