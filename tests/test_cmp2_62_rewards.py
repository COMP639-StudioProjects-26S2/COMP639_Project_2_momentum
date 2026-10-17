"""Reward shop authorization, pricing, rendering and transactional safeguards."""

from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import MagicMock, patch

from momentum import create_app
from momentum.rewards import equip_border, purchase_border


class RewardTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()
        access_patch = patch("momentum.routes.rewards.has_reward_access", return_value=True)
        self.access = access_patch.start()
        self.addCleanup(access_patch.stop)

    def login(self):
        with self.client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "steady"
            session["reward_csrf"] = "test-token"

    def test_login_preserves_border_and_subscription_reminder(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        expiry = datetime.now(timezone.utc) + timedelta(days=3)
        cursor.fetchone.return_value = (
            7, "steady", "hashed-password", "Pacific/Auckland", None,
            "premium", None, expiry, None, None, expiry, "gold",
        )
        with patch("momentum.routes.auth.get_db", return_value=connection), patch(
            "momentum.routes.auth.check_password_hash", return_value=True
        ):
            response = self.client.post('/login', data={"username": "steady", "password": "test"})
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as state:
            self.assertEqual(state["profile_border"], "gold")
            self.assertEqual(state["subscription_reminder_dismissed_for"], expiry.isoformat())

    def test_shop_requires_login(self):
        self.assertEqual(self.client.get("/rewards/").status_code, 302)
        self.assertEqual(self.client.post("/rewards/purchase").status_code, 302)

    def test_post_requires_csrf_even_when_logged_in(self):
        self.login()
        with patch("momentum.routes.rewards.get_db") as db:
            for token in ("", "incorrect"):
                response = self.client.post("/rewards/purchase", data={"csrf_token": token})
                self.assertEqual(response.status_code, 403)
            db.assert_not_called()

    def test_free_or_expired_account_cannot_open_buy_or_equip(self):
        self.login()
        self.access.return_value = False
        with patch("momentum.routes.rewards.get_db"), patch(
            "momentum.routes.rewards.purchase_border"
        ) as buy, patch("momentum.routes.rewards.equip_border") as equip, patch(
            "momentum.routes.rewards.award_streak_coins"
        ) as award:
            responses = [self.client.get('/rewards/')]
            responses += [self.client.post('/rewards/' + action, data={
                'csrf_token': 'test-token', 'border_key': 'blue'
            }) for action in ('purchase', 'equip')]
            for response in responses:
                self.assertEqual(response.status_code, 302)
                self.assertIn('/subscription/plans', response.location)
            buy.assert_not_called()
            equip.assert_not_called()
            award.assert_not_called()

    def test_server_price_and_user_id_control_purchase(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [(100, None), None]
        self.assertIsNone(purchase_border(cursor, 7, "blue"))
        queries = cursor.execute.call_args_list
        self.assertIn("FOR UPDATE", queries[1].args[0])
        debit = next(call for call in queries if "balance = balance -" in call.args[0])
        self.assertEqual(debit.args[1], (25, 7))
        ledger = next(call for call in queries if "INSERT INTO coin_transactions" in call.args[0])
        self.assertEqual(ledger.args[1], (7, -25, "Purchased Momentum Blue", "blue"))

    def test_insufficient_balance_does_not_debit_or_grant_border(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [(24, None), None]
        self.assertIn("enough coins", purchase_border(cursor, 7, "blue"))
        self.assertFalse(any("INSERT INTO owned_profile_borders" in call.args[0]
                             for call in cursor.execute.call_args_list))

    def test_duplicate_purchase_is_rejected(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [(100, None), (1,)]
        self.assertIn("already own", purchase_border(cursor, 7, "blue"))
        self.assertEqual(cursor.execute.call_count, 3)

    def test_unknown_border_is_rejected_before_database_access(self):
        cursor = MagicMock()
        self.assertIsNotNone(purchase_border(cursor, 7, "forged"))
        cursor.execute.assert_not_called()

    def test_unowned_border_cannot_be_equipped(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [(100, None), None]
        self.assertIn("Purchase", equip_border(cursor, 7, "teal"))
        self.assertFalse(any("SET equipped_border" in call.args[0]
                             for call in cursor.execute.call_args_list))

    def test_default_can_be_equipped_without_purchase(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = (0, "blue")
        self.assertIsNone(equip_border(cursor, 7, "default"))
        self.assertEqual(cursor.execute.call_args.args[1], (None, 7))

    def test_purchase_commits_and_failed_purchase_rolls_back(self):
        self.login()
        connection = MagicMock()
        with patch("momentum.routes.rewards.get_db", return_value=connection), patch(
            "momentum.routes.rewards.purchase_border", side_effect=[None, "Already owned"]
        ) as purchase:
            for _ in range(2):
                response = self.client.post("/rewards/purchase", data={
                    "csrf_token": "test-token", "border_key": "blue", "price": 0, "user_id": 99,
                })
                self.assertEqual(response.status_code, 302)
            self.assertEqual(purchase.call_args.args[1:], (7, "blue"))
        connection.commit.assert_called_once()
        connection.rollback.assert_called_once()

    def test_shop_renders_owned_equipped_unaffordable_and_history(self):
        self.login()
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [(30, "blue"), (2, 10), (2,)]
        cursor.fetchall.side_effect = [[("blue",)], [
            (25, "3-weekday streak milestone", datetime(2026, 10, 14)),
            (-25, "Purchased Momentum Blue", datetime(2026, 10, 14)),
        ]]
        profile = {"username": "steady", "timezone": "Pacific/Auckland", "profile_image_path": None}
        with patch("momentum.routes.rewards.get_db", return_value=connection), patch(
            "momentum.routes.rewards.fetch_profile", return_value=profile
        ), patch("momentum.routes.rewards.award_streak_coins"):
            response = self.client.get("/rewards/")
        self.assertEqual(response.status_code, 200)
        for text in (b"30", b"Equipped", b"45 more coins needed", b"Purchased Momentum Blue", b"+25", b"-25"):
            self.assertIn(text, response.data)
        self.assertIn(b"reward-border-sunrise", response.data)
        self.assertIn(b'name="csrf_token" value="test-token"', response.data)


if __name__ == "__main__":
    unittest.main()
