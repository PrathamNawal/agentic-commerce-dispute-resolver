from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from service import config
from service.auth import make_token, require
from service.models import ApiError

router = APIRouter()


class Login(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    role: Literal["viewer", "reviewer", "admin"]


@router.post("/auth/dev-login")
def dev_login(body: Login):
    if config.get("DEV_LOGIN") != "1":
        raise ApiError(404, "not_found", "Not Found.")
    return {"token": make_token(body.name, body.name, body.role)}


@router.get("/v1/me")
def me(user: dict = Depends(require("viewer"))):
    return user
