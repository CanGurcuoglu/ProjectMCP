import os


def actor_role() -> str:
    """Bu sunucu örneğinin hizmet verdiği ajanın rolü. Varsayılan: en düşük yetki."""
    return os.environ.get("ACTOR_ROLE", "viewer")

def actor_id() -> str:
    return f"agent:{actor_role()}"