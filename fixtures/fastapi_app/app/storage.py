"""In-memory storage for users and items. Reset on app restart."""

from __future__ import annotations

from threading import Lock
from typing import Any

_lock = Lock()
_users: dict[int, dict[str, Any]] = {}
_items: dict[int, dict[str, Any]] = {}
_next_user_id = 1
_next_item_id = 1


def reset() -> None:
    global _next_user_id, _next_item_id
    with _lock:
        _users.clear()
        _items.clear()
        _next_user_id = 1
        _next_item_id = 1


def add_user(username: str, password_hash: str) -> dict[str, Any]:
    global _next_user_id
    with _lock:
        for u in _users.values():
            if u["username"] == username:
                raise ValueError("username already exists")
        user = {"id": _next_user_id, "username": username,
                "password_hash": password_hash}
        _users[_next_user_id] = user
        _next_user_id += 1
        return user


def get_user_by_username(username: str) -> dict[str, Any] | None:
    for u in _users.values():
        if u["username"] == username:
            return u
    return None


def get_user(user_id: int) -> dict[str, Any] | None:
    return _users.get(user_id)


def add_item(owner_id: int, name: str, qty: int) -> dict[str, Any]:
    global _next_item_id
    with _lock:
        item = {"id": _next_item_id, "owner_id": owner_id, "name": name, "qty": qty}
        _items[_next_item_id] = item
        _next_item_id += 1
        return item


def list_items(owner_id: int) -> list[dict[str, Any]]:
    return [i for i in _items.values() if i["owner_id"] == owner_id]


def get_item(item_id: int) -> dict[str, Any] | None:
    return _items.get(item_id)


def delete_item(item_id: int) -> bool:
    with _lock:
        return _items.pop(item_id, None) is not None
