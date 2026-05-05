from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import storage
from app.deps import current_user_id

router = APIRouter(prefix="/items", tags=["items"])


class ItemReq(BaseModel):
    name: str
    qty: int


class Item(BaseModel):
    id: int
    owner_id: int
    name: str
    qty: int


@router.post("", response_model=Item)
def create_item(body: ItemReq, user_id: int = Depends(current_user_id)) -> Item:
    item = storage.add_item(user_id, body.name, body.qty)
    return Item(**item)


@router.get("", response_model=list[Item])
def list_my_items(user_id: int = Depends(current_user_id)) -> list[Item]:
    return [Item(**i) for i in storage.list_items(user_id)]


@router.delete("/{item_id}")
def delete_item(item_id: int, user_id: int = Depends(current_user_id)) -> dict:
    item = storage.get_item(item_id)
    if item is None or item["owner_id"] != user_id:
        raise HTTPException(status_code=404, detail="not found")
    storage.delete_item(item_id)
    return {"deleted": item_id}
