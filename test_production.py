import os
import sqlite3
import tempfile
import unittest

import production


class ProductionTests(unittest.TestCase):
    def test_migration_creates_required_tables(self):
        production.migrate_database()
        with sqlite3.connect(production.DATABASE_FILE) as connection:
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        self.assertIn("users", tables)
        self.assertIn("cards", tables)
        self.assertIn("notifications", tables)
        self.assertIn("password_reset_tokens", tables)

    def test_password_reset_token_is_one_time(self):
        import sqlite3

        production.migrate_database()
        username = "test-reset-user"
        with sqlite3.connect(production.DATABASE_FILE) as connection:
            connection.execute(
                "DELETE FROM users WHERE username = ?",
                (username,)
            )
            connection.execute(
                "DELETE FROM password_reset_tokens WHERE username = ?",
                (username,)
            )
            connection.execute(
                "INSERT INTO users "
                "(username, password_salt, password_hash, tier, role, created_at) "
                "VALUES (?, 'salt', 'old', 'Free', 'user', '2026-01-01')",
                (username,)
            )

        token = production.create_password_reset_token(username)
        self.assertTrue(
            production.consume_password_reset_token(
                username,
                token,
                "new",
                "new-salt"
            )
        )
        self.assertFalse(
            production.consume_password_reset_token(
                username,
                token,
                "newer",
                "newer-salt"
            )
        )

    def test_rate_limiter_blocks_after_limit(self):
        limiter = production.RateLimiter()
        self.assertTrue(limiter.allow("test", 2, 60))
        self.assertTrue(limiter.allow("test", 2, 60))
        self.assertFalse(limiter.allow("test", 2, 60))


if __name__ == "__main__":
    unittest.main()
