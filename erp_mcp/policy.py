READ = {"orders:read", "stock:read", "policies:read"}

ROLE_PERMISSIONS = {
    "viewer": set(READ),
    "analyst": READ | {"reports:read"},
    "operator": READ | {"reports:read", "customers:pii", "actions:request"},
    "manager": READ | {"reports:read", "customers:pii", "actions:request", "actions:approve"},
}


ALL_PERMISSIONS = set().union(*ROLE_PERMISSIONS.values())


class PermissionDenied(Exception):
    pass


def permissions_for(role: str) -> set:
    return ROLE_PERMISSIONS.get(role, set())  # bilinmeyen rol -> hiçbir izin


def is_allowed(role: str, permission: str) -> bool:
    return permission in permissions_for(role)


def require(role: str, permission: str) -> None:
    if not is_allowed(role, permission):
        raise PermissionDenied(f"Role '{role}' lacks permission '{permission}'.")