import asyncio
import json
from typing import Optional

import redis.asyncio as aioredis

from backend.config import REDIS_URL

TASK_TTL = 86400
IMPORTED_SESSIONS_KEY = "nexus:ui:imported_sessions"

_redis_pool: Optional[aioredis.Redis] = None
_redis_pubsub_pool: Optional[aioredis.Redis] = None


async def get_redis() -> aioredis.Redis:
    global _redis_pool
    if _redis_pool is None:
        _redis_pool = aioredis.from_url(
            REDIS_URL,
            decode_responses=True,
            max_connections=100,
            health_check_interval=30,
        )
    return _redis_pool


async def get_redis_pubsub() -> aioredis.Redis:
    global _redis_pubsub_pool
    if _redis_pubsub_pool is None:
        _redis_pubsub_pool = aioredis.from_url(
            REDIS_URL,
            decode_responses=True,
            max_connections=100,
            health_check_interval=30,
        )
    return _redis_pubsub_pool


async def close_redis():
    global _redis_pool, _redis_pubsub_pool
    if _redis_pool is not None:
        await _redis_pool.aclose()
        _redis_pool = None
    if _redis_pubsub_pool is not None:
        await _redis_pubsub_pool.aclose()
        _redis_pubsub_pool = None


async def task_push(r, task_id: str, data: str):
    event = f"data: {data}\n\n"
    await r.rpush(f"task:{task_id}:events", event)
    await r.publish(f"task:{task_id}", "new")
    await r.expire(f"task:{task_id}:events", TASK_TTL)


async def task_set_status(r, task_id: str, status: str):
    await r.set(f"task:{task_id}:status", status, ex=TASK_TTL)


async def task_get_status(r, task_id: str) -> Optional[str]:
    return await r.get(f"task:{task_id}:status")


async def task_exists(r, task_id: str) -> bool:
    return bool(await r.exists(f"task:{task_id}:status"))


async def cleanup_stale_tasks():
    """Mark tasks left in 'running' state from a previous server instance as done."""
    r = await get_redis()
    keys = []
    cursor = 0
    while True:
        cursor, batch = await r.scan(cursor, match="task:*:status", count=200)
        keys.extend(batch)
        if cursor == 0:
            break
    for key in keys:
        status = await r.get(key)
        if status == "running":
            task_id = key.split(":")[1]
            await r.set(key, "done")
            await r.rpush(
                f"task:{task_id}:events",
                f"data: {json.dumps({'type': 'done'})}\n\n",
            )
            await r.publish(f"task:{task_id}", "new")
