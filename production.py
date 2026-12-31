import os
import sqlite3
import time
from datetime import datetime, timedelta


DATABASE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "studysmarter.db")


def migrate_database():
    with sqlite3.connect(DATABASE_FILE) as connection:
        connection.executescript(
            """
            PRAGMA journal_mode=WAL;
            PRAGMA foreign_keys=ON;

            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_salt TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                tier TEXT NOT NULL DEFAULT 'Free',
                role TEXT NOT NULL DEFAULT 'user',
                created_at TEXT NOT NULL,
                last_login_at TEXT
            );

            CREATE TABLE IF NOT EXISTS cards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                front TEXT NOT NULL,
                back TEXT NOT NULL,
                interval INTEGER NOT NULL DEFAULT 1,
                ease REAL NOT NULL DEFAULT 2.5,
                due_date TEXT NOT NULL,
                repetitions INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL,
                read INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                action TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS password_reset_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                token_hash TEXT UNIQUE NOT NULL,
                expires_at TEXT NOT NULL,
                used INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_cards_due
                ON cards(username, due_date);
            CREATE INDEX IF NOT EXISTS idx_notifications_unread
                ON notifications(username, read);
            CREATE INDEX IF NOT EXISTS idx_audit_username
                ON audit_log(username, created_at);
            """
        )

        user_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(users)").fetchall()
        }
        if "role" not in user_columns:
            connection.execute(
                "ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user'"
            )
        if "last_login_at" not in user_columns:
            connection.execute("ALTER TABLE users ADD COLUMN last_login_at TEXT")

        version = connection.execute(
            "SELECT MAX(version) FROM schema_migrations"
        ).fetchone()[0]
        if version is None:
            connection.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (1, ?)",
                (datetime.now().isoformat(),)
            )


class RateLimiter:
    def __init__(self):
        self.events = {}

    def allow(self, key, limit, window_seconds=60):
        now = time.time()
        cutoff = now - window_seconds
        timestamps = [
            timestamp
            for timestamp in self.events.get(key, [])
            if timestamp >= cutoff
        ]
        if len(timestamps) >= limit:
            self.events[key] = timestamps
            return False
        timestamps.append(now)
        self.events[key] = timestamps
        return True


def create_password_reset_token(username):
    import hashlib
    import secrets

    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    expires_at = (datetime.now() + timedelta(minutes=30)).isoformat()
    with sqlite3.connect(DATABASE_FILE) as connection:
        connection.execute(
            "INSERT INTO password_reset_tokens "
            "(username, token_hash, expires_at, used, created_at) "
            "VALUES (?, ?, ?, 0, ?)",
            (username, token_hash, expires_at, datetime.now().isoformat())
        )
    return raw_token


def consume_password_reset_token(username, raw_token, new_password_hash, salt):
    import hashlib

    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    with sqlite3.connect(DATABASE_FILE) as connection:
        row = connection.execute(
            "SELECT id, expires_at FROM password_reset_tokens "
            "WHERE username = ? AND token_hash = ? AND used = 0",
            (username, token_hash)
        ).fetchone()
        if not row:
            return False
        if datetime.fromisoformat(row[1]) < datetime.now():
            return False
        connection.execute(
            "UPDATE users SET password_salt = ?, password_hash = ? WHERE username = ?",
            (salt, new_password_hash, username)
        )
        connection.execute(
            "UPDATE password_reset_tokens SET used = 1 WHERE id = ?",
            (row[0],)
        )
    return True
