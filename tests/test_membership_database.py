"""Opt-in trigger integration tests using private, rolled-back schemas."""

import os
import unittest
from pathlib import Path
from uuid import uuid4

import psycopg2
from dotenv import load_dotenv
from psycopg2 import sql

from momentum.repositories.project_members import invite_member, revoke_membership


@unittest.skipUnless(
    os.environ.get("MOMENTUM_MEMBERSHIP_DB_TESTS") == "1",
    "opt-in local PostgreSQL membership tests",
)
class MembershipDatabaseTests(unittest.TestCase):
    def setUp(self):
        load_dotenv()
        self.connection = psycopg2.connect(
            host=os.environ.get("DATABASE_HOST", "localhost"),
            port=os.environ.get("DATABASE_PORT", "5432"),
            dbname=os.environ.get("DATABASE_NAME"),
            user=os.environ.get("DATABASE_USER"),
            password=os.environ.get("DATABASE_PASSWORD"),
            connect_timeout=5,
        )
        self.addCleanup(self.connection.close)
        self.addCleanup(self.connection.rollback)
        with self.connection.cursor() as cursor:
            schema = sql.Identifier("membership_test_" + uuid4().hex)
            cursor.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
            cursor.execute(sql.SQL("SET LOCAL search_path TO {}").format(schema))
            cursor.execute("""
                CREATE TYPE project_role AS ENUM ('owner', 'collaborator', 'viewer');
                CREATE TABLE users (user_id BIGINT PRIMARY KEY);
                CREATE TABLE projects (project_id BIGINT PRIMARY KEY,
                    parent_project_id BIGINT REFERENCES projects);
                CREATE TABLE project_members (
                    project_id BIGINT REFERENCES projects,
                    user_id BIGINT REFERENCES users, role project_role NOT NULL,
                    PRIMARY KEY (project_id, user_id));
                CREATE TABLE time_entries (project_id BIGINT, user_id BIGINT);
                INSERT INTO users VALUES (1), (2);
                INSERT INTO projects VALUES (10, NULL), (20, 10), (30, 20);
                INSERT INTO project_members VALUES
                    (10, 1, 'owner'), (20, 1, 'owner'), (30, 1, 'owner');
                INSERT INTO time_entries VALUES (20, 2);
            """)
            root = Path(__file__).resolve().parents[1] / "sql"
            for filename in (
                "008_share_nested_projects.sql",
                "010_project_membership_revocations.sql",
            ):
                migration = (root / filename).read_text(encoding="utf-8")
                cursor.execute(migration.replace("BEGIN;", "").replace("COMMIT;", ""))

    def role(self, project_id):
        with self.connection.cursor() as cursor:
            cursor.execute(
                "SELECT role FROM project_members WHERE project_id = %s AND user_id = 2",
                (project_id,),
            )
            row = cursor.fetchone()
            return row[0] if row else None

    def test_child_opt_out_survives_hierarchy_rebuild_and_preserves_history(self):
        with self.connection.cursor() as cursor:
            self.assertTrue(invite_member(cursor, 10, 2, "collaborator", True))
            revoke_membership(cursor, 20, 2)
            cursor.execute(
                "UPDATE projects SET parent_project_id = NULL WHERE project_id = 20"
            )
            cursor.execute(
                "UPDATE projects SET parent_project_id = 10 WHERE project_id = 20"
            )
            cursor.execute("SELECT COUNT(*) FROM time_entries WHERE user_id = 2")
            self.assertEqual(cursor.fetchone()[0], 1)
        self.assertIsNone(self.role(20))
        self.assertEqual(self.role(10), "collaborator")
        self.assertEqual(self.role(30), "collaborator")

    def test_root_removal_preserves_independent_child_grant(self):
        with self.connection.cursor() as cursor:
            invite_member(cursor, 10, 2, "collaborator", True)
            cursor.execute("""
                INSERT INTO project_member_grants
                    (source_project_id, project_id, user_id, role)
                VALUES (20, 20, 2, 'viewer')
            """)
            revoke_membership(cursor, 10, 2)
        self.assertIsNone(self.role(10))
        self.assertEqual(self.role(20), "viewer")
        self.assertIsNone(self.role(30))

    def test_explicit_reinvitation_restores_access_and_transaction_can_roll_back(self):
        with self.connection.cursor() as cursor:
            invite_member(cursor, 10, 2, "collaborator", True)
            revoke_membership(cursor, 20, 2)
            cursor.execute("SAVEPOINT before_reinvite")
            self.assertTrue(invite_member(cursor, 20, 2, "viewer"))
            self.assertEqual(self.role(20), "viewer")
            cursor.execute("ROLLBACK TO SAVEPOINT before_reinvite")
        self.assertIsNone(self.role(20))
