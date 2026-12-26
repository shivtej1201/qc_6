"""asyncpg pool + JSONB codecs."""
from __future__ import annotations

import asyncio
import json
from typing import Dict, Optional

import asyncpg

from qc6.settings import settings

# One pool per event loop. A process normally runs one loop, so this is one pool; but an asyncpg pool only works on
# the loop that made it, and when two loops run in one process (an API server still shutting down while the next one
# starts, as test modules do, slowly enough on Windows to overlap) a single shared pool fails with "attached to a
# different loop" or "another operation is in progress".
_pools: Dict[asyncio.AbstractEventLoop, asyncpg.Pool] = {}


async def _init(conn: asyncpg.Connection) -> None:
    for t in ("json", "jsonb"):
        await conn.set_type_codec(t, encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


async def get_pool(dsn: Optional[str] = None) -> asyncpg.Pool:
    loop = asyncio.get_running_loop()
    for gone in [lp for lp in _pools if lp.is_closed()]:
        del _pools[gone]                          # its loop has ended; the pool can't be used or closed any more
    pool = _pools.get(loop)
    if pool is None:
        pool = _pools[loop] = await asyncpg.create_pool(dsn or settings.database_url, min_size=1, max_size=10, init=_init)
    return pool


async def close_pool() -> None:
    """Close this loop's pool (another loop's pool is closed by that loop)."""
    pool = _pools.pop(asyncio.get_running_loop(), None)
    if pool is not None:
        await pool.close()


async def connect(dsn: Optional[str] = None) -> asyncpg.Connection:
    conn = await asyncpg.connect(dsn or settings.database_url)
    await _init(conn)
    return conn
