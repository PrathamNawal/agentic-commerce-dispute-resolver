"""`uvicorn service.main:app`. Includes the router of every module in service/routers/."""

import importlib
import logging
import pkgutil
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from service import config, db, routers
from service.models import ApiError

log = logging.getLogger("service")


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


@asynccontextmanager
async def _lifespan(app: FastAPI):
    app.state.pool = db.make_pool()
    yield
    app.state.pool.close()


def create_app() -> FastAPI:
    config.check_common()
    config.jwt_secret()
    app = FastAPI(title="Dispute resolver", lifespan=_lifespan)
    origins = [o.strip() for o in config.get("CORS_ORIGINS").split(",") if o.strip()]
    if origins:
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])
    for module in pkgutil.iter_modules(routers.__path__):
        app.include_router(importlib.import_module(f"service.routers.{module.name}").router)

    @app.exception_handler(ApiError)
    async def api_error(_: Request, e: ApiError):
        return _error(e.status, e.code, e.message)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, e: RequestValidationError):
        first = e.errors()[0]
        where = ".".join(str(p) for p in first["loc"] if p != "body")
        return _error(422, "invalid", f"{where}: {first['msg']}." if where else f"{first['msg']}.")

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, e: HTTPException):
        return _error(e.status_code, "not_found" if e.status_code == 404 else "http_error", f"{e.detail}.")

    @app.exception_handler(psycopg.DataError)
    async def unstorable(_: Request, e: psycopg.DataError):
        log.warning("rejected input: %s", type(e).__name__)
        return _error(422, "invalid", "The request has text or numbers that cannot be stored.")

    @app.exception_handler(Exception)
    async def crash(_: Request, e: Exception):
        log.exception("unhandled error")
        return _error(500, "internal", "Something went wrong on the server.")

    return app


app = create_app()
