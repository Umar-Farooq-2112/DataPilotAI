"""The shared async Redis client, used by the api readiness check and the worker."""

from functools import lru_cache

import redis.asyncio as redis

from core.common.settings import get_settings


@lru_cache
def get_redis() -> redis.Redis:
    return redis.from_url(get_settings().redis_url, decode_responses=True)
