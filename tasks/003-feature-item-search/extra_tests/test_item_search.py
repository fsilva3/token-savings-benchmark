def _register(client, username):
    r = client.post("/auth/register", json={"username": username, "password": "pw"})
    assert r.status_code == 200
    return r.json()["access_token"]


def test_search_substring_case_insensitive(client):
    token = _register(client, "alice")
    h = {"Authorization": f"Bearer {token}"}
    for name in ["Widget", "Gadget", "wonderful_thing"]:
        client.post("/items", json={"name": name, "qty": 1}, headers=h)

    r = client.get("/items/search?q=WiD", headers=h)
    assert r.status_code == 200
    names = sorted(i["name"] for i in r.json())
    assert names == ["Widget"]


def test_search_empty_query_returns_all(client):
    token = _register(client, "alice")
    h = {"Authorization": f"Bearer {token}"}
    for name in ["a", "b", "c"]:
        client.post("/items", json={"name": name, "qty": 1}, headers=h)
    r = client.get("/items/search?q=", headers=h)
    assert r.status_code == 200
    assert len(r.json()) == 3


def test_search_does_not_leak_other_users(client):
    a = _register(client, "alice")
    b = _register(client, "bob")
    client.post("/items", json={"name": "alice-thing", "qty": 1},
                headers={"Authorization": f"Bearer {a}"})
    client.post("/items", json={"name": "alice-other", "qty": 1},
                headers={"Authorization": f"Bearer {a}"})

    r = client.get("/items/search?q=alice", headers={"Authorization": f"Bearer {b}"})
    assert r.status_code == 200
    assert r.json() == []


def test_search_requires_auth(client):
    assert client.get("/items/search?q=x").status_code == 401
