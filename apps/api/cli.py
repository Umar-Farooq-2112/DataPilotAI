"""`python -m apps.api.cli create_admin` (SPEC-003 R1): creates the single admin user.

Reads `ADMIN_EMAIL`/`ADMIN_PASSWORD` from settings (environment), prompting for whichever is
unset. Refuses if an admin already exists unless `--reset-password` is passed.
"""

import argparse
import asyncio
import getpass
import sys

from sqlalchemy import select

from core.common.bootstrap import ensure_defaults
from core.common.db import session_scope
from core.common.ids import new_id
from core.common.models import Tenant, User
from core.common.passwords import WeakPassword, hash_password
from core.common.settings import get_settings
from core.observability.logging import configure_logging, get_logger

logger = get_logger(__name__)


class AdminAlreadyExists(RuntimeError):
    """Raised when an admin exists and --reset-password was not passed."""


def _read_credentials() -> tuple[str, str]:
    settings = get_settings()
    email = settings.admin_email or input("Admin email: ")
    if settings.admin_password is not None:
        password = settings.admin_password.get_secret_value()
    else:
        password = getpass.getpass("Admin password: ")
    return email, password


async def create_admin(email: str, password: str, *, reset_password: bool) -> None:
    password_hash = hash_password(password)  # raises WeakPassword before touching the database

    await ensure_defaults()
    async with session_scope() as db:
        tenant = (await db.execute(select(Tenant).limit(1))).scalars().first()
        assert tenant is not None, "ensure_defaults() must create the default tenant"

        stmt = select(User).where(User.tenant_id == tenant.id, User.role == "admin")
        existing = (await db.execute(stmt)).scalars().first()

        if existing is not None and not reset_password:
            raise AdminAlreadyExists(
                "An admin user already exists; pass --reset-password to change the password."
            )

        if existing is not None:
            existing.email = email
            existing.password_hash = password_hash
        else:
            db.add(
                User(
                    id=new_id("usr"),
                    tenant_id=tenant.id,
                    email=email,
                    password_hash=password_hash,
                    role="admin",
                )
            )
        await db.commit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m apps.api.cli")
    subparsers = parser.add_subparsers(dest="command", required=True)
    create_parser = subparsers.add_parser("create_admin", help="create or reset the admin user")
    create_parser.add_argument("--reset-password", action="store_true")
    args = parser.parse_args(argv)

    configure_logging(get_settings().log_level)
    email, password = _read_credentials()
    try:
        asyncio.run(create_admin(email, password, reset_password=args.reset_password))
    except WeakPassword as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except AdminAlreadyExists as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"Admin user ready: {email}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
