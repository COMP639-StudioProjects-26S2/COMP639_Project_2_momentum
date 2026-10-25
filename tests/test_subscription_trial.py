import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import psycopg2

from momentum import create_app
from momentum.routes.subscription_trial import trial_eligibility


START = datetime(2026, 9, 23, 10, 30, tzinfo=timezone.utc)
END = datetime(2026, 10, 23, 10, 30, tzinfo=timezone.utc)


def state(tier="free", *, used=False, started=None, ends=None, stored=None):
    return {
        "effective_tier": tier,
        "stored_status": stored,
        "trial_used": used,
        "trial_started_at": started,
        "trial_ends_at": ends,
    }


class SubscriptionTrialTests(unittest.TestCase):
    def setUp(self):
        # Keep fixed subscription fixtures independent of the machine's date.
        clock_patch = patch("momentum.subscription_state.datetime", wraps=datetime)
        clock = clock_patch.start()
        self.addCleanup(clock_patch.stop)
        clock.now.return_value = datetime(2026, 9, 24, tzinfo=timezone.utc)
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "andy"

    def test_trial_routes_are_registered(self):
        routes = {rule.rule for rule in self.app.url_map.iter_rules()}
        self.assertIn("/subscription/trial", routes)
        self.assertIn("/subscription/trial/confirm", routes)
        self.assertIn("/subscription/trial/success", routes)

    def test_login_is_required_for_trial_and_confirmation(self):
        client = self.app.test_client()
        get_response = client.get("/subscription/trial")
        post_response = client.post("/subscription/trial/confirm")
        self.assertEqual(get_response.status_code, 302)
        self.assertEqual(post_response.status_code, 302)
        self.assertIn("/login", get_response.headers["Location"])
        self.assertIn("/login", post_response.headers["Location"])

    def test_eligible_account_sees_one_month_trial_without_payment_fields(self):
        with patch(
            "momentum.routes.subscription_trial.current_subscription_state",
            return_value=state(),
        ):
            response = self.client.get("/subscription/trial")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"one month", response.data)
        self.assertIn(b"No payment", response.data)
        self.assertIn(b"Start my Free Trial", response.data)
        self.assertNotIn(b"card number", response.data.lower())
        self.assertNotIn(b"cvv", response.data.lower())

    def test_active_trial_shows_saved_dates_and_cannot_be_started_again(self):
        active = state("trial", used=True, started=START, ends=END, stored="trial")
        with patch(
            "momentum.routes.subscription_trial.current_subscription_state",
            return_value=active,
        ):
            response = self.client.get("/subscription/trial")
        self.assertIn(b"Your Free Trial is active", response.data)
        self.assertIn(b"23 Sep 2026, 10:30", response.data)
        self.assertIn(b"23 Oct 2026, 10:30", response.data)
        self.assertNotIn(b"Start my Free Trial", response.data)

    def test_used_trial_remains_ineligible_after_expiry(self):
        expired = state("free", used=True, started=START, ends=END, stored="trial")
        self.assertEqual(trial_eligibility(expired), "used")
        with patch(
            "momentum.routes.subscription_trial.current_subscription_state",
            return_value=expired,
        ):
            response = self.client.get("/subscription/trial")
        self.assertIn(b"Free Trial already used", response.data)
        self.assertNotIn(b"Start my Free Trial", response.data)

    def test_active_premium_account_is_ineligible(self):
        premium = state("premium", used=False, stored="premium")
        with patch(
            "momentum.routes.subscription_trial.current_subscription_state",
            return_value=premium,
        ):
            response = self.client.get("/subscription/trial")
        self.assertIn(b"Premium is already active", response.data)
        self.assertNotIn(b"Start my Free Trial", response.data)

    def test_confirmation_calls_atomic_database_function_and_commits(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (END,)
        with patch(
            "momentum.routes.subscription_trial.get_db", return_value=connection
        ):
            response = self.client.post("/subscription/trial/confirm")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/subscription/trial/success")
        query, values = cursor.execute.call_args.args
        self.assertIn("start_premium_trial", query)
        self.assertEqual(values, (7,))
        self.assertNotIn("INSERT", query.upper())
        connection.commit.assert_called_once()
        connection.rollback.assert_not_called()
        with self.client.session_transaction() as session:
            self.assertEqual(session["subscription_status"], "trial")
            self.assertEqual(session["subscription_expires_at"], END.isoformat())

    def test_resubmission_uses_the_same_idempotent_database_operation(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [(END,), (END,)]
        with patch(
            "momentum.routes.subscription_trial.get_db", return_value=connection
        ):
            first = self.client.post("/subscription/trial/confirm")
            second = self.client.post("/subscription/trial/confirm")
        self.assertEqual(first.headers["Location"], "/subscription/trial/success")
        self.assertEqual(second.headers["Location"], "/subscription/trial/success")
        calls = cursor.execute.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(call.args[1] == (7,) for call in calls))
        self.assertTrue(all("start_premium_trial" in call.args[0] for call in calls))

    def test_database_failure_rolls_back_without_success(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.execute.side_effect = psycopg2.DatabaseError("simulated failure")
        with patch(
            "momentum.routes.subscription_trial.get_db", return_value=connection
        ):
            response = self.client.post("/subscription/trial/confirm")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/subscription/trial")
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()

    def test_database_guard_message_is_clear_when_trial_was_used(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.execute.side_effect = psycopg2.DatabaseError(
            "This account has already used its free trial"
        )
        with patch(
            "momentum.routes.subscription_trial.get_db", return_value=connection
        ):
            self.client.post("/subscription/trial/confirm")
        with self.client.session_transaction() as session:
            messages = [message for _, message in session.get("_flashes", [])]
        self.assertTrue(any("already used its one free trial" in item for item in messages))

    def test_success_page_displays_start_and_expiry_dates(self):
        active = state("trial", used=True, started=START, ends=END, stored="trial")
        with patch(
            "momentum.routes.subscription_trial.current_subscription_state",
            return_value=active,
        ):
            response = self.client.get("/subscription/trial/success")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Welcome to Premium", response.data)
        self.assertIn(b"23 Sep 2026, 10:30", response.data)
        self.assertIn(b"23 Oct 2026, 10:30", response.data)

    def test_success_page_redirects_when_trial_is_not_active(self):
        with patch(
            "momentum.routes.subscription_trial.current_subscription_state",
            return_value=state(),
        ):
            response = self.client.get("/subscription/trial/success")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/subscription/trial")


if __name__ == "__main__":
    unittest.main()
