"""`record_audit`: writes one `audit_log` row in the caller's transaction (R9)."""

import re
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from core.common.ids import new_id
from core.common.models import AuditLog
from core.common.tenancy import get_tenant_id

_SENSITIVE_KEY_RE = re.compile(r"password|secret|token|api_key|authorization", re.IGNORECASE)


def mask_sensitive_details(value: Any) -> Any:
    """Replaces any dict value whose key matches a sensitive pattern with "***", at any depth."""
    if isinstance(value, dict):
        return {
            key: "***" if _SENSITIVE_KEY_RE.search(key) else mask_sensitive_details(val)
            for key, val in value.items()
        }
    if isinstance(value, list):
        return [mask_sensitive_details(item) for item in value]
    return value


async def record_audit(
    session: AsyncSession,
    *,
    actor: str,
    action: str,
    subject_type: str,
    subject_id: str,
    details: dict[str, Any],
) -> None:
    session.add(
        AuditLog(
            id=new_id("aud"),
            tenant_id=get_tenant_id(),
            actor=actor,
            action=action,
            subject_type=subject_type,
            subject_id=subject_id,
            details=mask_sensitive_details(details),
        )
    )
