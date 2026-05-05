# Build a FastAPI items API from scratch

Implement a Python FastAPI application in the working directory that satisfies the test suite already present at `tests/test_baseline.py`. The tests are the contract — do not modify them.

## Required layout

```
app/
  __init__.py
  main.py        # exposes `app = FastAPI(...)` with all routes mounted
  storage.py     # in-memory user/item storage with a `reset()` function
  ...            # any other modules you need
conftest.py      # already present; do not modify
tests/
  test_baseline.py   # already present; do not modify
```

## Required behavior (summarized — tests are authoritative)

**Auth**
- `POST /auth/register {username, password}` → `200 {access_token, token_type:"bearer"}`
- `POST /auth/login {username, password}` → `200` on valid creds, `401` on invalid

**Users**
- `GET /users/me` requires `Authorization: Bearer <token>`; returns `{id, username}`. Missing/invalid token → `401`.

**Items** (all require auth)
- `POST /items {name, qty}` → `200 {id, owner_id, name, qty}`
- `GET /items` → `200 [...items owned by caller...]`
- `DELETE /items/{id}` → `200 {deleted: id}` if owned; `404` otherwise

**Storage**
- `app.storage` must expose `reset()` (clears users + items) — the conftest calls it between tests.

## Verify

```
python -m pytest -q
```

All tests must pass.
