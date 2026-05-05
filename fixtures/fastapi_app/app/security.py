"""JWT helpers and password hashing."""

from __future__ import annotations

import hashlib
import os
import time

import jwt

JWT_SECRET = os.environ.get("BENCH_JWT_SECRET", "dev-secret-not-for-prod")
JWT_ALG = "HS256"
TOKEN_TTL_SECONDS = 3600


def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def verify_password(password: str, password_hash: str) -> bool:
    return hash_password(password) == password_hash


def make_token(user_id: int) -> str:
    now = int(time.time())
    payload = {"sub": str(user_id), "iat": now, "exp": now + TOKEN_TTL_SECONDS}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)


def decode_token(token: str) -> int:
    """Returns user_id. Raises jwt errors on invalid/expired."""
    payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
    return int(payload["sub"])
