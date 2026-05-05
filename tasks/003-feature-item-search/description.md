# Feature: search items by name substring

Add a new endpoint `GET /items/search?q=<query>` that returns the authenticated user's items whose `name` contains the query string (case-insensitive substring match).

- Requires authentication, like the other `/items` endpoints
- Returns `200` with a JSON list of items in the same shape as `GET /items`
- If `q` is missing or empty, return all of the user's items
- Items belonging to other users must never appear

The acceptance test `tests/test_item_search.py` is already in place and must pass. Existing baseline tests must continue to pass.

Run `python -m pytest -q` to verify.
