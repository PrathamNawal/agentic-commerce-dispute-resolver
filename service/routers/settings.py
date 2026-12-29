from fastapi import APIRouter, Depends, Request

from service import db
from service.auth import require
from service.models import ApiError, SettingsIn

router = APIRouter(prefix="/v1/settings")


@router.get("")
def read(request: Request, user: dict = Depends(require("viewer"))):
    with request.app.state.pool.connection() as conn:
        return db.get_settings(conn)


@router.put("")
def write(body: SettingsIn, request: Request, user: dict = Depends(require("admin"))):
    from service import audit

    with request.app.state.pool.connection() as conn:
        with conn.transaction():
            # Waits for a refund that is being sent right now (the worker holds a share lock).
            changed = conn.execute(
                "UPDATE settings SET automation_level = %s, kill_switch = %s, version = version + 1 "
                "WHERE id = 1 AND version = %s",
                (body.automation_level, body.kill_switch, body.version),
            ).rowcount
            if not changed:
                raise ApiError(409, "conflict", "The settings have changed. Reload them.")
            audit.append(conn, actor=user["sub"], action="settings_changed", case_id=None,
                         data={"automation_level": body.automation_level, "kill_switch": body.kill_switch})
        return db.get_settings(conn)
