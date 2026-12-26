from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from service import audit, config, users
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


class CodeLogin(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    code: str = Field(min_length=1, max_length=200)


class NewUser(BaseModel):
    username: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{1,39}$")
    role: Literal["viewer", "reviewer", "admin"]


@router.post("/auth/login")
def login(body: CodeLogin, request: Request):
    with request.app.state.pool.connection() as conn:
        role = users.check(conn, body.username, body.code)
    if role is None:
        raise ApiError(401, "bad_login", "That name and code do not match.")
    return {"token": make_token(body.username, body.username, role, account=True)}


@router.get("/v1/users")
def list_users(request: Request, user: dict = Depends(require("admin"))):
    with request.app.state.pool.connection() as conn:
        return {"items": conn.execute("SELECT username, role FROM users ORDER BY username").fetchall()}


@router.post("/v1/users", status_code=201)
def add_user(body: NewUser, request: Request, user: dict = Depends(require("admin"))):
    with request.app.state.pool.connection() as conn, conn.transaction():
        code = users.add(conn, body.username, body.role, user["sub"])
        if code is None:
            raise ApiError(409, "conflict", "That name is already in use.")
        audit.append(conn, actor=user["sub"], action="user_added", case_id=None, data={"username": body.username, "role": body.role})
    return {"username": body.username, "role": body.role, "code": code}


@router.delete("/v1/users/{username}")
def remove_user(username: str, request: Request, user: dict = Depends(require("admin"))):
    if username in (users.ADMIN, user["sub"]):
        raise ApiError(422, "invalid", "You cannot remove the main admin or yourself.")
    with request.app.state.pool.connection() as conn, conn.transaction():
        if not conn.execute("DELETE FROM users WHERE username = %s", (username,)).rowcount:
            raise ApiError(404, "not_found", "No one has that name.")
        audit.append(conn, actor=user["sub"], action="user_removed", case_id=None, data={"username": username})
    return {"removed": username}


@router.get("/v1/me")
def me(user: dict = Depends(require("viewer"))):
    return user
