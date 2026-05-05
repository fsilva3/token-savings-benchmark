from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app import storage
from app.security import hash_password, make_token, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterReq(BaseModel):
    username: str
    password: str


class LoginReq(BaseModel):
    username: str
    password: str


class TokenResp(BaseModel):
    access_token: str
    token_type: str = "bearer"


@router.post("/register", response_model=TokenResp)
def register(body: RegisterReq) -> TokenResp:
    try:
        user = storage.add_user(body.username, hash_password(body.password))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return TokenResp(access_token=make_token(user["id"]))


@router.post("/login", response_model=TokenResp)
def login(body: LoginReq) -> TokenResp:
    user = storage.get_user_by_username(body.username)
    if user is None or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="invalid credentials")
    return TokenResp(access_token=make_token(user["id"]))
