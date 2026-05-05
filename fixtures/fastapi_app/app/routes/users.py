from fastapi import APIRouter, Depends

from app import storage
from app.deps import current_user_id

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me")
def me(user_id: int = Depends(current_user_id)) -> dict:
    user = storage.get_user(user_id)
    return {"id": user["id"], "username": user["username"]}
