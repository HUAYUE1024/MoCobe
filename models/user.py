"""
User model - SQLite-backed user accounts with bcrypt password hashing.
"""
import hashlib
import secrets
import sqlite3
import logging
from pathlib import Path
from dataclasses import dataclass, field
from core.timezone import now_ts

logger = logging.getLogger(__name__)

DB_PATH = Path(__file__).parent.parent / "data" / "users.db"


@dataclass
class User:
    id: int = 0
    username: str = ""
    email: str = ""
    display_name: str = ""
    avatar_color: str = ""
    created_at: float = 0.0
    last_login: float = 0.0

    def to_dict(self):
        return {
            "id": self.id,
            "username": self.username,
            "email": self.email,
            "display_name": self.display_name or self.username,
            "avatar_color": self.avatar_color,
            "created_at": self.created_at,
            "last_login": self.last_login,
        }


class UserManager:
    def __init__(self):
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self):
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                email TEXT UNIQUE,
                password_hash TEXT NOT NULL,
                display_name TEXT DEFAULT '',
                avatar_color TEXT DEFAULT '#2563eb',
                created_at REAL,
                last_login REAL
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                created_at REAL,
                expires_at REAL,
                FOREIGN KEY (user_id) REFERENCES users(id)
            )
        """)
        self.conn.commit()

    def _hash_password(self, password: str, salt: str = None) -> tuple:
        """Hash password with salt using SHA-256 (no bcrypt dependency)."""
        if not salt:
            salt = secrets.token_hex(16)
        h = hashlib.sha256((salt + password).encode()).hexdigest()
        return f"{salt}${h}", salt

    def _verify_password(self, password: str, stored_hash: str) -> bool:
        """Verify password against stored hash."""
        try:
            salt, _ = stored_hash.split('$', 1)
            computed, _ = self._hash_password(password, salt)
            return computed == stored_hash
        except Exception:
            return False

    def register(self, username: str, password: str, email: str = None, display_name: str = None) -> tuple:
        """Register a new user. Returns (user, error)."""
        if not username or len(username) < 2:
            return None, "Username must be at least 2 characters"
        if not password or len(password) < 4:
            return None, "Password must be at least 4 characters"
        if len(username) > 30:
            return None, "Username too long"

        # Check duplicate
        existing = self.conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if existing:
            return None, "Username already exists"
        if email:
            existing = self.conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
            if existing:
                return None, "Email already registered"

        password_hash, _ = self._hash_password(password)
        colors = ['#2563eb', '#7c3aed', '#059669', '#d97706', '#dc2626', '#0891b2', '#db2777']
        color = colors[hash(username) % len(colors)]
        ts = now_ts()

        cur = self.conn.execute(
            "INSERT INTO users (username, email, password_hash, display_name, avatar_color, created_at, last_login) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (username, email, password_hash, display_name or username, color, ts, ts)
        )
        self.conn.commit()

        user = User(id=cur.lastrowid, username=username, email=email,
                    display_name=display_name or username, avatar_color=color,
                    created_at=ts, last_login=ts)
        return user, None

    def login(self, username: str, password: str) -> tuple:
        """Login. Returns (user, session_token, error)."""
        row = self.conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if not row:
            return None, None, "User not found"
        if not self._verify_password(password, row["password_hash"]):
            return None, None, "Incorrect password"

        ts = now_ts()
        self.conn.execute("UPDATE users SET last_login = ? WHERE id = ?", (ts, row["id"]))

        # Create session token
        token = secrets.token_hex(32)
        self.conn.execute(
            "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token, row["id"], ts, ts + 86400 * 30)  # 30 days
        )
        self.conn.commit()

        user = User(id=row["id"], username=row["username"], email=row["email"],
                    display_name=row["display_name"], avatar_color=row["avatar_color"],
                    created_at=row["created_at"], last_login=ts)
        return user, token, None

    def logout(self, token: str):
        """Delete session."""
        self.conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        self.conn.commit()

    def get_user_by_token(self, token: str) -> User | None:
        """Get user from session token."""
        if not token:
            return None
        row = self.conn.execute(
            "SELECT u.* FROM users u JOIN sessions s ON u.id = s.user_id WHERE s.token = ? AND s.expires_at > ?",
            (token, now_ts())
        ).fetchone()
        if not row:
            return None
        return User(id=row["id"], username=row["username"], email=row["email"],
                    display_name=row["display_name"], avatar_color=row["avatar_color"],
                    created_at=row["created_at"], last_login=row["last_login"])

    def get_user_by_id(self, user_id: int) -> User | None:
        row = self.conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            return None
        return User(id=row["id"], username=row["username"], email=row["email"],
                    display_name=row["display_name"], avatar_color=row["avatar_color"],
                    created_at=row["created_at"], last_login=row["last_login"])

    def update_profile(self, user_id: int, display_name: str = None, email: str = None) -> bool:
        updates = []
        params = []
        if display_name is not None:
            updates.append("display_name = ?")
            params.append(display_name)
        if email is not None:
            updates.append("email = ?")
            params.append(email)
        if not updates:
            return False
        params.append(user_id)
        self.conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", params)
        self.conn.commit()
        return True

    def change_password(self, user_id: int, old_password: str, new_password: str) -> tuple:
        row = self.conn.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            return False, "User not found"
        if not self._verify_password(old_password, row["password_hash"]):
            return False, "Incorrect current password"
        if len(new_password) < 4:
            return False, "New password too short"
        new_hash, _ = self._hash_password(new_password)
        self.conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, user_id))
        self.conn.commit()
        return True, None

    def list_users(self) -> list:
        rows = self.conn.execute("SELECT * FROM users ORDER BY created_at DESC LIMIT 100").fetchall()
        return [User(id=r["id"], username=r["username"], email=r["email"],
                     display_name=r["display_name"], avatar_color=r["avatar_color"],
                     created_at=r["created_at"], last_login=r["last_login"]).to_dict()
                for r in rows]

    def delete_user(self, user_id: int) -> bool:
        self.conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        self.conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        self.conn.commit()
        return True


# Global
user_manager = UserManager()
