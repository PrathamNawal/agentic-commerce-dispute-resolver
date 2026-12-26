"""HS256 bearer tokens. Use `user = Depends(require("reviewer"))` on a route."""

import time

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from service import config
from service.models import ApiError

ROLES = ("viewer", "reviewer", "admin")  # each includes the ones before it
_bearer = HTTPBearer(auto_error=False)


def make_token(sub: str, name: str, role: str, ttl: int = 8 * 3600) -> str:
    claims = {"sub": sub, "name": name, "role": role, "exp": int(time.time()) + ttl}
    return jwt.encode(claims, config.jwt_secret(), algorithm="HS256")


def require(minimum: str):
    def dependency(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> dict:
        try:
            claims = jwt.decode(
                creds.credentials if creds else "",
                config.jwt_secret(),
                algorithms=["HS256"],
                options={"require": ["sub", "exp"]},
            )
            user = {"sub": str(claims["sub"]), "name": str(claims["name"]), "role": claims["role"]}
            rank = ROLES.index(user["role"])
        except (jwt.PyJWTError, KeyError, ValueError):
            raise ApiError(401, "unauthorized", "A valid bearer token is required.")
        if rank < ROLES.index(minimum):
            raise ApiError(403, "forbidden", f"This needs the {minimum} role.")
        return user

    return dependency
