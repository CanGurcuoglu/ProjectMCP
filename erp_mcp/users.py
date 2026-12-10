"""Kullanıcı kayıtları ve giriş doğrulama.

    python -m erp_mcp.users create alice --role manager
    python -m erp_mcp.users list
    python -m erp_mcp.users token alice --minutes 60  # DEV ONLY
"""
import argparse
import getpass
import sys

import psycopg

from . import auth, db
from .services import ValidationError

ROLES = ("viewer", "analyst", "operator", "manager")
_DUMMY_HASH = auth.hash_password("dummy-password-used-for-timing")


def create_user(conn, username: str, password: str, role: str) -> dict:
    username = username.strip().lower()
    if not username:
        raise ValidationError("Username is required.")
    if role not in ROLES:
        raise ValidationError(f"role must be one of {ROLES}.")
    if len(password) < 8:
        raise ValidationError("Password must be at least 8 characters.")
    try:
        return conn.execute(
            "INSERT INTO users (username, password_hash, role) VALUES (%s, %s, %s) "
            "RETURNING id, username, role",
            (username, auth.hash_password(password), role),
        ).fetchone()
    except psycopg.errors.UniqueViolation as exc:
        raise ValidationError("Username already exists.") from exc


def current_role(conn, user_id: int) -> str | None:
    """Kullanıcının veritabanındaki GÜNCEL rolü; kullanıcı yoksa None."""
    row = conn.execute("SELECT role FROM users WHERE id = %s", (user_id,)).fetchone()
    return row["role"] if row else None


def authenticate(conn, username: str, password: str) -> dict | None:
    """Doğruysa {id, username, role}, değilse None. Hangisinin yanlış olduğunu belli etmez."""
    row = conn.execute(
        "SELECT id, username, role, password_hash FROM users WHERE username = %s",
        (username.strip().lower(),),
    ).fetchone()
    if row is None:
        auth.verify_password(_DUMMY_HASH, password)  # kullanıcı yokken de aynı süre harcansın
        return None
    if not auth.verify_password(row["password_hash"], password):
        return None
    return {"id": row["id"], "username": row["username"], "role": row["role"]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="erp_mcp.users")
    sub = parser.add_subparsers(dest="cmd", required=True)
    create = sub.add_parser("create")
    create.add_argument("username")
    create.add_argument("--role", required=True, choices=ROLES)
    sub.add_parser("list")
    token = sub.add_parser("token", help="DEV ONLY: mint an MCP token for an existing user")
    token.add_argument("username")
    token.add_argument("--minutes", type=int, default=60)
    args = parser.parse_args(argv)

    try:
        with db.connect() as conn:
            if args.cmd == "list":
                for u in conn.execute("SELECT id, username, role FROM users ORDER BY id"):
                    print(f"{u['id']:>3}  {u['username']:<20} {u['role']}")
                return 0
            if args.cmd == "token":
                row = conn.execute(
                    "SELECT id, role FROM users WHERE username = %s",
                    (args.username.strip().lower(),),
                ).fetchone()
                if not row:
                    print("Error: no such user.")
                    return 1
                tok = auth.create_token(
                    row["id"], row["role"], auth.AUDIENCE_MCP, args.minutes * 60
                )
                print(tok)
                return 0
            password = getpass.getpass("Password: ")
            if password != getpass.getpass("Repeat: "):
                print("Error: passwords do not match.")
                return 1
            user = create_user(conn, args.username, password, args.role)
            print(f"Created user {user['username']} (id {user['id']}, role {user['role']}).")
            return 0
    except ValidationError as exc:
        print(f"Error: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
