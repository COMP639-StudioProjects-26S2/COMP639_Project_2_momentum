"""Expiry reminder boundaries, rendering, and login-session dismissal."""

import unittest
from datetime import datetime, timedelta, timezone

from flask import render_template, session

from momentum import create_app
from momentum.subscription_state import subscription_expiry_reminder, store_subscription_session


class SubscriptionReminderTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})

        @self.app.get("/reminder-test")
        def reminder_page():
            return render_template("base.html")

        self.client = self.app.test_client()

    def sign_in(self, status="premium", days=3):
        with self.client.session_transaction() as state:
            state["user_id"] = 7
            state["username"] = "test"
            state["subscription_status"] = status
            state["subscription_expires_at"] = (
                datetime.now(timezone.utc) + timedelta(days=days)
            ).isoformat()

    def test_window_boundaries_and_plan_types(self):
        now = datetime(2030, 1, 1, tzinfo=timezone.utc)
        with self.app.test_request_context():
            session["user_id"] = 7
            for plan in ("premium", "trial"):
                session["subscription_status"] = plan
                for delta, expected in ((timedelta(seconds=-1), False),
                                        (timedelta(0), False),
                                        (timedelta(seconds=1), True),
                                        (timedelta(days=7), True),
                                        (timedelta(days=7, seconds=1), False)):
                    session["subscription_expires_at"] = (now + delta).isoformat()
                    self.assertEqual(bool(subscription_expiry_reminder(now)), expected)
            session["subscription_status"] = "free"
            self.assertIsNone(subscription_expiry_reminder(now))

    def test_local_date_and_malformed_expiry(self):
        with self.app.test_request_context():
            session.update(user_id=7, subscription_status="trial",
                           subscription_expires_at="2030-01-01T12:00:00+00:00")
            reminder = subscription_expiry_reminder(datetime(2030, 1, 1, tzinfo=timezone.utc))
            self.assertEqual(reminder, {"plan": "Trial", "date": "02 Jan 2030"})
            session["subscription_expires_at"] = "invalid"
            self.assertIsNone(subscription_expiry_reminder())

    def test_banner_management_link_and_dismissal_persist_across_pages(self):
        self.sign_in()
        page = self.client.get("/reminder-test")
        self.assertIn(b"Your Premium subscription expires on", page.data)
        self.assertIn(b'href="/subscription/manage"', page.data)
        with self.client.session_transaction() as state:
            token = state["subscription_reminder_token"]
        response = self.client.post("/subscription/reminder/dismiss", data={
            "token": token, "next": "/reminder-test"})
        self.assertEqual(response.status_code, 302)
        self.assertNotIn(b"Your Premium subscription expires on",
                         self.client.get("/reminder-test").data)
        self.client.get("/logout")
        self.sign_in()
        self.assertIn(b"Your Premium subscription expires on",
                      self.client.get("/reminder-test").data)

    def test_dismiss_requires_token_and_disallows_external_redirect(self):
        self.sign_in()
        self.client.get("/reminder-test")
        self.assertEqual(self.client.post("/subscription/reminder/dismiss").status_code, 403)
        with self.client.session_transaction() as state:
            token = state["subscription_reminder_token"]
        response = self.client.post("/subscription/reminder/dismiss", data={
            "token": token, "next": "//example.com"})
        self.assertEqual(response.location, "/projects/")

    def test_renewal_removes_reminder_and_anonymous_never_sees_it(self):
        self.assertNotIn(b"Subscription expiry reminder", self.client.get("/reminder-test").data)
        self.sign_in()
        with self.app.test_request_context():
            session["user_id"] = 7
            store_subscription_session("premium", datetime.now(timezone.utc) + timedelta(days=30))
            self.assertIsNone(subscription_expiry_reminder())
        for status, days in (("free", 3), ("premium", -1), ("premium", 30)):
            self.sign_in(status, days)
            self.assertNotIn(b"Subscription expiry reminder", self.client.get("/reminder-test").data)


if __name__ == "__main__":
    unittest.main()
