"""Her tool'u sarar: kimlik doğrulama, yetki, hata dönüşümü ve audit kaydı."""
import functools
import inspect
import logging

from . import db, identity, policy, services
from .util import jsonable

log = logging.getLogger("erp_mcp")


def guarded(permission: str):
    def decorator(fn):
        sig = inspect.signature(fn)

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            bound = dict(sig.bind(*args, **kwargs).arguments)
            ctx = bound.pop("ctx", None)  # MCP bağlamı: audit'e girmez
            actor = "anonymous"
            try:
                who = identity.from_context(ctx)
                actor = who.actor
                policy.require(who.role, permission)
                with identity.use(who):
                    result, outcome = fn(*args, **kwargs), "ok"
            except identity.Unauthenticated as exc:
                result = {"error": "unauthenticated", "message": str(exc)}
                outcome = "unauthenticated"
            except policy.PermissionDenied as exc:
                result, outcome = {"error": "permission_denied", "message": str(exc)}, "denied"
            except services.ValidationError as exc:
                result, outcome = {"error": "invalid_request", "message": str(exc)}, "rejected"
            except services.Unavailable:
                log.exception("tool %s: dependency unavailable", fn.__name__)
                result = {
                    "error": "service_unavailable",
                    "message": "A required service is temporarily unavailable. Try again later.",
                }
                outcome = "error"
            except Exception:
                log.exception("tool %s failed", fn.__name__)
                result = {
                    "error": "internal_error",
                    "message": "Unexpected error; see server logs.",
                }
                outcome = "error"
            with db.connect() as conn:
                services.audit(conn, actor, fn.__name__, bound, outcome)
            return jsonable(result)

        return wrapper

    return decorator
