"""Passwords and login tokens, with the standard library only.

Passwords are stored as scrypt hashes with a random salt. A login returns a random bearer token;
only its SHA-256 hash is stored, so a copy of the database cannot be used to log in.
"""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from app import config

# scrypt cost settings from the Python docs' recommended range: slow to brute-force, ~50 ms here.
SCRYPT = {"n": 2**14, "r": 8, "p": 1}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    _, salt, digest = stored.split("$")
    attempt = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **SCRYPT)
    return hmac.compare_digest(attempt.hex(), digest)


def new_token() -> tuple[str, str, str]:
    """A fresh token: (token for the client, hash to store, expiry time to store)."""
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(hours=config.TOKEN_HOURS)
    return token, token_hash(token), expires.isoformat(timespec="seconds")


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
