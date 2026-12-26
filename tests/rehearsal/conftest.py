import importlib.util
import sys
import types

# Stage 2 owns service.auth. Until it is merged, stand in a fake with the same call shape.
if importlib.util.find_spec("service.auth") is None:
    from fastapi import Header, HTTPException

    def require_role(role):
        def check(authorization: str | None = Header(None)):
            if authorization != "Bearer test":
                raise HTTPException(401, "no token")

        return check

    sys.modules["service.auth"] = types.SimpleNamespace(require_role=require_role)
