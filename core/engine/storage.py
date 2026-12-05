"""Object storage for step payloads over `STEP_INLINE_MAX_BYTES` (R1/AC13).

Payloads are plain JSON documents (a node's `input`/`output` dict), never customer-database
connections, so this module talks to MinIO/S3 directly via `aioboto3` rather than going through
`core/connectors`/`core/db_gateway` (those gateways are for customer databases only).
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

import aioboto3
from botocore.exceptions import ClientError

from core.common.settings import get_settings

PAYLOAD_PREFIX = "engine/payloads"


@lru_cache
def _session() -> aioboto3.Session:
    return aioboto3.Session()


def payload_key(run_id: str, step_id: str, kind: str) -> str:
    return f"{PAYLOAD_PREFIX}/{run_id}/{step_id}/{kind}.json"


async def put_payload(key: str, value: dict[str, Any]) -> None:
    settings = get_settings()
    body = json.dumps(value, separators=(",", ":")).encode("utf-8")
    async with _session().client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
    ) as client:
        try:
            await client.put_object(
                Bucket=settings.s3_bucket, Key=key, Body=body, ContentType="application/json"
            )
        except ClientError as exc:
            # Nothing provisions this bucket ahead of time (no SPEC covers it); self-heal instead
            # of crashing every step whose payload happens to be large enough to spill out of the
            # inline-storage threshold.
            if exc.response.get("Error", {}).get("Code") != "NoSuchBucket":
                raise
            await client.create_bucket(Bucket=settings.s3_bucket)
            await client.put_object(
                Bucket=settings.s3_bucket, Key=key, Body=body, ContentType="application/json"
            )


async def get_payload(key: str) -> dict[str, Any]:
    settings = get_settings()
    async with _session().client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
    ) as client:
        response = await client.get_object(Bucket=settings.s3_bucket, Key=key)
        body = await response["Body"].read()
    result: dict[str, Any] = json.loads(body)
    return result


def inline_byte_size(value: dict[str, Any]) -> int:
    return len(json.dumps(value, separators=(",", ":")).encode("utf-8"))


__all__ = ["payload_key", "put_payload", "get_payload", "inline_byte_size", "PAYLOAD_PREFIX"]
