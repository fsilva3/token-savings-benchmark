# Fix: expired tokens are accepted

A bug was introduced in the auth flow. After a JWT's `exp` claim has passed, requests using that token still succeed — the API should reject them with `401 invalid token`.

The new test `tests/test_token_expiry.py::test_expired_token_rejected` reproduces the issue and currently fails. Fix the implementation so that the test passes. **Do not modify the test file.**

All existing baseline tests in `tests/test_baseline.py` must still pass.

Run `python -m pytest -q` to verify.
