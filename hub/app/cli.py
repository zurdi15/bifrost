"""Break-glass and token administration, run inside the hub's container:

    docker exec bifrost-hub python -m app.cli login-link
    docker exec bifrost-hub python -m app.cli token create --kind service --name bot

Having a shell there is the proof of authority: this is how the first
service token is made before anyone can log in, and how to get back in when
the identity provider is down and no session is left.
"""

import argparse
import sys
import time

from sqlalchemy import select

from app.auth.credentials import TOKEN_PREFIX, mint_code, mint_token, serialize_token
from app.config import settings
from app.db import init_engine, session_scope
from app.models import MachineToken


def _login_link(args: argparse.Namespace) -> int:
    with session_scope() as session:
        code = mint_code(session, "break_glass", {}, args.minutes * 60)
    path = f"/api/v1/auth/break-glass?code={code}"
    if settings.public_base:
        print(f"{settings.public_base}{path}")
    else:
        print(path)
        print("(BIFROST_PUBLIC_URL is not set: open it on the hub's address)", file=sys.stderr)
    print(f"valid for {args.minutes} min, once", file=sys.stderr)
    return 0


def _token_create(args: argparse.Namespace) -> int:
    scopes = [s.strip() for s in args.scope.split(",") if s.strip()] if args.scope else None
    try:
        with session_scope() as session:
            row, token = mint_token(
                session, kind=args.kind, name=args.name, scopes=scopes, created_by="cli"
            )
            info = serialize_token(row)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(token)
    print(
        f"#{info['id']} {info['kind']} {info['name']!r} scopes={','.join(info['scopes'])} "
        "— shown once, store it now",
        file=sys.stderr,
    )
    return 0


def _token_list(args: argparse.Namespace) -> int:
    with session_scope() as session:
        stmt = select(MachineToken).order_by(MachineToken.id)
        if args.kind:
            stmt = stmt.where(MachineToken.kind == args.kind)
        for row in session.scalars(stmt):
            info = serialize_token(row)
            state = "revoked" if info["revoked_at"] else "active"
            print(
                f"{info['id']:>4}  {info['kind']:<8}  {info['prefix']:<12}  {state:<7}  "
                f"{','.join(info['scopes']):<14}  {info['name']}"
            )
    return 0


def _token_revoke(args: argparse.Namespace) -> int:
    with session_scope() as session:
        row = session.get(MachineToken, args.id)
        if row is None:
            print(f"error: no token #{args.id}", file=sys.stderr)
            return 1
        row.revoked_at = row.revoked_at or int(time.time())
    print(f"token #{args.id} revoked", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    link = sub.add_parser("login-link", help="print a one-time operator login link")
    link.add_argument("--minutes", type=int, default=10)
    link.set_defaults(func=_login_link)

    token = sub.add_parser("token", help="machine tokens")
    tsub = token.add_subparsers(dest="token_command", required=True)
    create = tsub.add_parser("create", help="create a token and print it once")
    create.add_argument("--kind", choices=["service", "producer"], required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--scope", help="comma list: operate,notify (default by kind)")
    create.set_defaults(func=_token_create)
    listing = tsub.add_parser("list", help="list tokens (never their secrets)")
    listing.add_argument("--kind", choices=list(TOKEN_PREFIX))
    listing.set_defaults(func=_token_list)
    revoke = tsub.add_parser("revoke", help="revoke a token by id")
    revoke.add_argument("id", type=int)
    revoke.set_defaults(func=_token_revoke)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    init_engine()
    from app.main import run_migrations

    run_migrations()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
