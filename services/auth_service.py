"""Authentication helpers for registering and logging in users."""

import base64
import hashlib
import hmac
import secrets

from data.repositories import UsersRepo
from services.errors import AuthError

class AuthService:
    """Handle user registration and login using password hashing."""

    def __init__(self, users_repo: UsersRepo | None = None) -> None:
        """Optionally inject a custom users repo (useful for testing)."""
        self._users = users_repo or UsersRepo()

    @staticmethod
    def _hash_password(password: str, salt: bytes | None = None) -> str:
        """Return a salted PBKDF2 hash stored as `<salt_b64>$<hash_b64>`."""
        salt = salt or secrets.token_bytes(16)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
        return f"{base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"

    @staticmethod
    def _verify_password(password: str, stored: str) -> bool:
        """Check a plaintext password against a stored salted hash."""
        try:
            salt_b64, dk_b64 = stored.split("$", 1)
            salt = base64.b64decode(salt_b64.encode())
            expected = base64.b64decode(dk_b64.encode())
        except Exception:
            return False

        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
        return hmac.compare_digest(actual, expected)

    def register(self, username: str, password: str) -> int:
        """Validate inputs, ensure uniqueness, and create the user."""
        if not username or len(username) < 3:
            raise AuthError("Username must be at least 3 characters.")
        if not password or len(password) < 8:
            raise AuthError("Password must be at least 8 characters.")

        if self._users.get_by_name(username) is not None:
            raise AuthError("User already exists.")

        return self._users.create_user(username, self._hash_password(password))

    def login(self, username: str, password: str) -> int:
        """Authenticate credentials, returning the user ID on success."""
        record = self._users.get_by_name(username)
        if record is None or not self._verify_password(password, record.password_hash):
            raise AuthError("Invalid username/password.")
        return record.user_id
