"""The Redis response cache (R4): exact match on tenant, provider, model, normalized request.

Only used when a `generate()` call passes `cacheable=True`; a cache hit skips the provider call
entirely and the gateway records a `usd = 0` cost entry with purpose suffix `.cache_hit` (R4).
"""

import hashlib
import json

from redis.asyncio import Redis

from core.llm_gateway.types import GenerateRequest, GenerateResponse

CACHE_KEY_PREFIX = "llmgw:cache"


def cache_key(*, tenant_id: str, provider: str, model: str, req: GenerateRequest) -> str:
    payload = req.model_dump(mode="json", exclude={"context"})
    normalized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(f"{tenant_id}:{provider}:{model}:{normalized}".encode()).hexdigest()
    return f"{CACHE_KEY_PREFIX}:{digest}"


class ResponseCache:
    def __init__(self, redis: Redis, ttl_s: int) -> None:
        self._redis = redis
        self._ttl_s = ttl_s

    async def get(self, key: str) -> GenerateResponse | None:
        raw = await self._redis.get(key)
        if raw is None:
            return None
        return GenerateResponse.model_validate_json(raw)

    async def set(self, key: str, response: GenerateResponse) -> None:
        await self._redis.set(key, response.model_dump_json(), ex=self._ttl_s)
