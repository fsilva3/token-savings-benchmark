from fastapi import Header, HTTPException

from app import storage
from app.security import decode_token


def current_user_id(authorization: str = Header(default="")) -> int:
    if not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    token = authorization.split(" ", 1)[1].strip()
    try:
        user_id = decode_token(token)
    except Exception:
        raise HTTPException(status_code=401, detail="invalid token")
    if storage.get_user(user_id) is None:
        raise HTTPException(status_code=401, detail="user not found")
    return user_id
