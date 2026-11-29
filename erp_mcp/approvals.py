"""İnsan onay konsolu (CLI).

    python -m erp_mcp.approvals list
    python -m erp_mcp.approvals approve 1 --by can --note "tamam"
    python -m erp_mcp.approvals reject 1 --by can --note "yanlis siparis"
"""
import argparse
import json
import os
import sys

from . import db, policy, services


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="erp_mcp.approvals")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="bekleyen talepleri göster")
    for name in ("approve", "reject"):
        p = sub.add_parser(name)
        p.add_argument("id", type=int)
        p.add_argument("--by", required=True, help="onaylayan kişinin adı")
        p.add_argument("--note")
    args = parser.parse_args(argv)

    if args.cmd != "list":
        try:
            policy.require(os.environ.get("APPROVER_ROLE", "manager"), "actions:approve")
        except policy.PermissionDenied as exc:
            print(f"Denied: {exc}")
            return 1

    try:
        with db.connect() as conn:
            if args.cmd == "list":
                print(json.dumps(services.list_pending(conn), indent=2, default=str))
                return 0
            actor = f"human:{args.by}"
            result = services.decide(conn, args.id, args.cmd == "approve", actor, args.note)
            services.audit(conn, actor, f"decision:{args.cmd}", {"id": args.id, "note": args.note}, "ok")
            print(json.dumps(result, indent=2, default=str))
            return 0
    except services.ValidationError as exc:
        print(f"Error: {exc}")
        with db.connect() as conn:
            services.audit(
                conn, f"human:{args.by}", f"decision:{args.cmd}", {"id": args.id}, "rejected"
            )
        return 1


if __name__ == "__main__":
    sys.exit(main())