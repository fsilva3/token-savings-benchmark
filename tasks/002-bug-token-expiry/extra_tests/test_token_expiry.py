"""Acceptance test for the bug-fix task. Copied into tests/ at run time."""

import time

import jwt

from app.security import JWT_ALG, JWT_SECRET


def _expired_token(user_id: int) -> str:
    now = int(time.time())
    payload = {"sub": str(user_id), "iat": now - 7200, "exp": now - 60}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)


def test_expired_token_rejected(client):
    # Register so the user exists in storage, then forge an expired token for them.
    r = client.post("/auth/register", json={"username": "bob", "password": "pw"})
    assert r.status_code == 200

    expired = _expired_token(1)
    h = {"Authorization": f"Bearer {expired}"}
    r = client.get("/users/me", headers=h)
    assert r.status_code == 401, f"expected 401 for expired token, got {r.status_code}"
