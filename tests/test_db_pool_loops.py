"""qc6.db.pool keeps one pool per event loop (P7.2: the Windows run).

Each browser test module starts its own API server on its own loop. On Windows a server could still be shutting down
when the next one started; with one shared pool the new server got the old loop's pool and every query failed
("attached to a different loop"), so pages never loaded.
"""
import asyncio
import os
import threading

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"    # like every module: before qc6.settings is first imported

from qc6.db import pool as P  # noqa: E402


def test_two_live_loops_each_get_a_working_pool(migrated):
    ready, done, seen = threading.Event(), threading.Event(), {}

    def first_server():
        async def go():
            pool = await P.get_pool(migrated)
            seen["a"] = (pool, await pool.fetchval("SELECT 1"))
            ready.set()
            while not done.is_set():                  # still running, like a server that hasn't finished shutting down
                await asyncio.sleep(0.02)
            seen["a_again"] = await P.get_pool(migrated)
            await P.close_pool()
        asyncio.run(go())

    t = threading.Thread(target=first_server)
    t.start()
    assert ready.wait(30)

    async def second_server():
        pool = await P.get_pool(migrated)
        got = await pool.fetchval("SELECT 2")
        same = pool is await P.get_pool(migrated)
        await P.close_pool()
        return pool, got, same
    pool_b, got_b, same_b = asyncio.run(second_server())
    done.set()
    t.join(30)

    assert seen["a"][1] == 1 and got_b == 2
    assert same_b and seen["a_again"] is seen["a"][0]      # one pool per loop, reused within it
    assert pool_b is not seen["a"][0]                      # never another loop's pool
    assert P._pools == {}                                  # each loop closed its own


def test_a_pool_left_by_an_ended_loop_is_dropped(migrated):
    async def leave_it_open():
        await P.get_pool(migrated)                         # the loop ends without close_pool
    asyncio.run(leave_it_open())

    async def next_loop():
        pool = await P.get_pool(migrated)
        got = await pool.fetchval("SELECT 3")
        await P.close_pool()
        return got
    assert asyncio.run(next_loop()) == 3
    assert P._pools == {}
