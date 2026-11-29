import functools
import inspect
import logging

from . import config, db, policy, services
from .util import jsonable

log = logging.getLogger("erp_mcp")


def guarded(permission: str):
    def decorator(fn):
        sig = inspect.signature(fn)

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            role, actor = config.actor_role(), config.actor_id()
            bound = dict(sig.bind(*args, **kwargs).arguments)
            try:
                policy.require(role, permission)
                result, outcome = fn(*args, **kwargs), "ok"
            except policy.PermissionDenied as exc:
                result, outcome = {"error": "permission_denied", "message": str(exc)}, "denied"
            except services.ValidationError as exc:
                result, outcome = {"error": "invalid_request", "message": str(exc)}, "rejected"
            except Exception:
                log.exception("tool %s failed", fn.__name__)
                result = {"error": "internal_error", "message": "Unexpected error; see server logs."}
                outcome = "error"
            with db.connect() as conn:
                services.audit(conn, actor, fn.__name__, bound, outcome)
            return jsonable(result)

        return wrapper

    return decorator