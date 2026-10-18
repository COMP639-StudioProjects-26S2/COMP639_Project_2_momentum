"""Opt-in PostgreSQL checks: MOMENTUM_REWARD_DB_TESTS=1. All data rolls back."""

from datetime import timedelta
import os
from pathlib import Path
import unittest
from uuid import uuid4
from unittest.mock import patch

import psycopg2
from dotenv import load_dotenv

from momentum.rewards import award_streak_coins, equip_border, purchase_border
from momentum import create_app


@unittest.skipUnless(os.environ.get("MOMENTUM_REWARD_DB_TESTS") == "1", "opt-in local PostgreSQL tests")
class RewardDatabaseTests(unittest.TestCase):
    def setUp(self):
        load_dotenv()
        self.connection = psycopg2.connect(
            host=os.environ.get("DATABASE_HOST", "localhost"),
            port=os.environ.get("DATABASE_PORT", "5432"),
            dbname=os.environ.get("DATABASE_NAME"), user=os.environ.get("DATABASE_USER"),
            password=os.environ.get("DATABASE_PASSWORD"),
        )
        self.addCleanup(self.connection.close)
        self.addCleanup(self.connection.rollback)
        with self.connection.cursor() as cursor:
            # A private transactional schema keeps production tables untouched.
            schema = "reward_test_" + uuid4().hex
            cursor.execute('CREATE SCHEMA "' + schema + '"')
            cursor.execute('SET LOCAL search_path TO "' + schema + '"')
            cursor.execute("""CREATE TABLE users (user_id BIGINT PRIMARY KEY, timezone TEXT,
                username TEXT DEFAULT 'steady', email TEXT DEFAULT 'steady@example.test',
                first_name TEXT, last_name TEXT, description TEXT, profile_image_path TEXT);
                CREATE TABLE time_entries (time_entry_id BIGINT GENERATED ALWAYS AS IDENTITY,
                user_id BIGINT, start_timestamp TIMESTAMPTZ, end_timestamp TIMESTAMPTZ);
                INSERT INTO users (user_id, timezone) VALUES
                    (7, 'Pacific/Auckland'), (8, 'Pacific/Auckland');""")
            cursor.execute("""CREATE FUNCTION subscription_tier_at(BIGINT) RETURNS TEXT
                LANGUAGE SQL AS $$ SELECT 'premium'::TEXT $$""")
            migration = (Path(__file__).resolve().parents[1] / "sql/014_streak_rewards.sql").read_text()
            # These minimal-schema unit fixtures test reward storage only.
            # Development accounts require the complete application schema.
            migration = migration.split("-- Development reward test accounts.")[0]
            cursor.execute(migration.replace("BEGIN;", "").replace("COMMIT;", ""))
            # Idempotent migration, including the ownership constraint.
            cursor.execute(migration.replace("BEGIN;", "").replace("COMMIT;", ""))
            cursor.execute("SELECT (CURRENT_TIMESTAMP AT TIME ZONE 'Pacific/Auckland')::DATE")
            today = cursor.fetchone()[0]
            self.days = []
            day = today
            while len(self.days) < 20:
                if day.weekday() < 5:
                    self.days.append(day)
                day -= timedelta(days=1)
            self.days.reverse()

    def add_days(self, days, user_id=7):
        with self.connection.cursor() as cursor:
            for day in days:
                cursor.execute("""INSERT INTO time_entries (user_id, start_timestamp, end_timestamp)
                    VALUES (%s, (%s::DATE + TIME '09:00') AT TIME ZONE 'Pacific/Auckland',
                    (%s::DATE + TIME '10:00') AT TIME ZONE 'Pacific/Auckland')""", (user_id, day, day))

    def state(self):
        with self.connection.cursor() as cursor:
            cursor.execute("SELECT balance, equipped_border FROM reward_wallets WHERE user_id = 7")
            wallet = cursor.fetchone()
            cursor.execute("SELECT COUNT(*) FROM coin_transactions WHERE user_id = 7")
            return wallet, cursor.fetchone()[0]

    def test_milestones_replays_edits_and_new_streak(self):
        self.add_days(self.days[:10])
        award_streak_coins(self.connection, 7)
        self.assertEqual(self.state(), ((235, None), 3))
        award_streak_coins(self.connection, 7)
        self.assertEqual(self.state(), ((235, None), 3))
        # Delete and restore the exact qualifying entries: no second payout.
        with self.connection.cursor() as cursor:
            cursor.execute("DELETE FROM time_entries")
        self.add_days(self.days[:10])
        award_streak_coins(self.connection, 7)
        self.assertEqual(self.state(), ((235, None), 3))
        # Skip a weekday, then build a new five-day streak.
        self.add_days(self.days[11:16])
        award_streak_coins(self.connection, 7)
        self.assertEqual(self.state(), ((320, None), 5))

    def test_buy_equip_duplicate_and_insufficient_balance(self):
        self.add_days(self.days[:3])
        award_streak_coins(self.connection, 7)
        with self.connection.cursor() as cursor:
            self.assertIsNone(purchase_border(cursor, 7, "blue"))
            self.assertIsNotNone(purchase_border(cursor, 7, "blue"))
            self.assertIsNotNone(purchase_border(cursor, 7, "teal"))
            self.assertIsNotNone(equip_border(cursor, 8, "blue"))
            self.assertIsNone(equip_border(cursor, 7, "blue"))
        self.assertEqual(self.state(), ((0, "blue"), 2))
        with self.connection.cursor() as cursor:
            self.assertIsNone(equip_border(cursor, 7, "default"))
        self.assertEqual(self.state(), ((0, None), 2))

    def test_backfilled_days_cannot_repay_an_existing_run(self):
        self.add_days(self.days[4:14])
        award_streak_coins(self.connection, 7)
        self.assertEqual(self.state(), ((235, None), 3))
        self.add_days(self.days[:4])
        award_streak_coins(self.connection, 7)
        self.assertEqual(self.state(), ((235, None), 3))

    def test_free_account_cannot_earn_coins(self):
        self.add_days(self.days[:10])
        with self.connection.cursor() as cursor:
            cursor.execute("""CREATE OR REPLACE FUNCTION subscription_tier_at(BIGINT)
                RETURNS TEXT LANGUAGE SQL AS $$ SELECT 'free'::TEXT $$""")
        award_streak_coins(self.connection, 7)
        self.assertEqual(self.state(), ((0, None), 0))

    def test_overlaps_and_other_users_do_not_qualify(self):
        self.add_days(self.days[:5], 8)
        self.add_days(self.days[:2])
        self.add_days([self.days[1]])  # Both overlapping entries are excluded.
        award_streak_coins(self.connection, 7)
        self.assertEqual(self.state(), ((0, None), 0))

    def test_purchase_rollback_preserves_balance_and_ownership(self):
        self.add_days(self.days[:3])
        award_streak_coins(self.connection, 7)
        with self.connection.cursor() as cursor:
            cursor.execute("SAVEPOINT purchase")
            self.assertIsNone(purchase_border(cursor, 7, "blue"))
            cursor.execute("ROLLBACK TO SAVEPOINT purchase")
            self.assertIsNotNone(equip_border(cursor, 7, "blue"))
        self.assertEqual(self.state(), ((25, None), 1))

    def test_shop_purchase_equip_and_new_session_with_real_database(self):
        self.add_days(self.days[:5])
        app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        client = app.test_client()
        # Routes can finish their transaction without committing test fixtures.
        connection = self.connection
        class TransactionFixture:
            def cursor(self):
                return connection.cursor()
            def commit(self):
                pass
            def rollback(self):
                pass
        with client.session_transaction() as session:
            session["user_id"] = 7
            session["username"] = "steady"
        with patch("momentum.routes.rewards.get_db", return_value=TransactionFixture()):
            response = client.get("/rewards/")
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"Coin history", response.data)
            with client.session_transaction() as session:
                token = session["reward_csrf"]
            for action in ("purchase", "equip"):
                response = client.post("/rewards/" + action, data={
                    "csrf_token": token, "border_key": "blue",
                }, follow_redirects=True)
                self.assertEqual(response.status_code, 200)
            self.assertEqual(self.state(), ((60, "blue"), 3))
            # A fresh client must load saved ownership/equipped state from SQL.
            fresh = app.test_client()
            with fresh.session_transaction() as session:
                session["user_id"] = 7
                session["username"] = "steady"
            response = fresh.get("/rewards/")
            self.assertIn(b"reward-border-blue", response.data)
            self.assertIn(b"Purchased Momentum Blue", response.data)
            self.assertEqual(self.state(), ((60, "blue"), 3))


if __name__ == "__main__":
    unittest.main()
