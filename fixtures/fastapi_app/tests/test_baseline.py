"""Baseline tests — these MUST pass on the unmodified fixture so the green
baseline is verifiable. Feature/bug tasks add new tests on top of these."""


def _register(client, username="alice", password="pw"):
    r = client.post("/auth/register", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def test_root(client):
    assert client.get("/").status_code == 200


def test_register_and_login(client):
    _register(client)
    r = client.post("/auth/login", json={"username": "alice", "password": "pw"})
    assert r.status_code == 200
    assert "access_token" in r.json()


def test_login_wrong_password(client):
    _register(client)
    r = client.post("/auth/login", json={"username": "alice", "password": "wrong"})
    assert r.status_code == 401


def test_me_requires_auth(client):
    assert client.get("/users/me").status_code == 401


def test_items_crud(client):
    token = _register(client)
    h = {"Authorization": f"Bearer {token}"}
    r = client.post("/items", json={"name": "widget", "qty": 5}, headers=h)
    assert r.status_code == 200
    item_id = r.json()["id"]

    r = client.get("/items", headers=h)
    assert r.status_code == 200
    assert len(r.json()) == 1

    r = client.delete(f"/items/{item_id}", headers=h)
    assert r.status_code == 200
