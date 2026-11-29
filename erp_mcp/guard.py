import functools
import logging

from . import config, policy, services
from .util import jsonable

log = logging.getLogger("erp_mcp")


def guarded(permission: str):
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                policy.require(config.actor_role(), permission)
                result = fn(*args, **kwargs)
            except policy.PermissionDenied as exc:
                result = {"error": "permission_denied", "message": str(exc)}
            except services.ValidationError as exc:
                result = {"error": "invalid_request", "message": str(exc)}
            except Exception:
                log.exception("tool %s failed", fn.__name__)
                result = {"error": "internal_error", "message": "Unexpected error; see server logs."}
            return jsonable(result)

        return wrapper

    return decorator