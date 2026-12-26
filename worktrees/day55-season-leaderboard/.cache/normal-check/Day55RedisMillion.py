"""Normal million-member ranking and cursor acceptance against a private Redis."""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

root = Path.cwd()
sys.path.insert(0, str(root))
from services.storage.redis_store import CacheError, RedisStore

MEMBERS = 1_000_000
BATCH = 512
EPOCH = (1 << 64) - 1

def p99(values):
    return sorted(values)[(len(values) * 99 + 99) // 100 - 1]

async def exercise(socket_path):
    store = RedisStore(namespace="day55", unix_socket_path=socket_path, max_members=MEMBERS,
                       max_batch=BATCH, io_timeout=2)
    try:
        started = time.perf_counter()
        for start in range(1, MEMBERS + 1, BATCH):
            await store.put_season_scores(
                "all-tied", ((pid, 1500) for pid in range(start, min(MEMBERS + 1, start + BATCH))))
        load_s = time.perf_counter() - started
        assert await store.freeze_season("all-tied", EPOCH) == MEMBERS
        assert await store.freeze_season("all-tied", EPOCH) == MEMBERS
        try:
            await store.put_season_scores("all-tied", ((1, 2000),))
        except CacheError as error:
            assert error.category == "season_frozen"
        else:
            raise AssertionError("frozen score update was accepted")
        print(json.dumps(dict(stage="frozen", members=MEMBERS, load_s=load_s)), flush=True)

        top_ns = []
        expected_top = tuple((pid, 1500) for pid in range(MEMBERS, MEMBERS - 100, -1))
        for _ in range(1000):
            started = time.perf_counter_ns()
            top = await store.season_top("all-tied")
            top_ns.append(time.perf_counter_ns() - started)
            assert top == expected_top

        observed, cursor, pages = 0, None, 0
        page_ns = []
        while True:
            started = time.perf_counter_ns()
            page = await store.season_page("all-tied", EPOCH, cursor=cursor)
            page_ns.append(time.perf_counter_ns() - started)
            assert page.total == MEMBERS and page.offset == observed
            count = len(page.rows)
            assert page.rows == tuple((pid, 1500)
                for pid in range(MEMBERS - observed, MEMBERS - observed - count, -1))
            observed += count
            pages += 1
            cursor = page.next_cursor
            if cursor is None:
                break
        assert observed == MEMBERS and pages == 10_000
        memory = await store._client.info("memory")
        slowlog = await store._client.slowlog_get(16)
        result = dict(members=MEMBERS, loaded_seconds=load_s, epoch=EPOCH, pages=pages,
                      page_size=100, duplicate_members=0, missing_members=0,
                      oracle_matches=observed, top_samples=len(top_ns),
                      top100_p99_ns=p99(top_ns), cursor_page_p99_ns=p99(page_ns),
                      redis_peak_heap_bytes=memory["used_memory_peak"],
                      redis_rss_bytes=memory["used_memory_rss"],
                      slowlog_sample_entries=len(slowlog),
                      slowlog_sample_max_us=max((v["duration"] for v in slowlog), default=0))
        assert result["top100_p99_ns"] <= 50_000_000
        return result
    finally:
        await store.close()
        assert store.stats["closed"] and store.stats["active_operations"] == 0

with tempfile.TemporaryDirectory(prefix="arena-day55-") as temporary:
    directory = Path(temporary)
    socket = directory / "redis.sock"
    with (directory / "redis.log").open("wb") as log:
        service = subprocess.Popen(
            ["/usr/bin/redis-server", "--port", "0", "--unixsocket", str(socket),
             "--unixsocketperm", "700", "--dir", temporary, "--save", "", "--appendonly", "no",
             "--maxmemory", "384mb", "--maxmemory-policy", "noeviction"],
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 5
            while not socket.exists() and service.poll() is None and time.monotonic() < deadline:
                time.sleep(.01)
            assert socket.exists() and service.poll() is None
            result = asyncio.run(exercise(socket))
        finally:
            if service.poll() is None:
                service.terminate()
            service.wait(timeout=10)
        assert service.returncode == 0
result["graceful"] = True
result["passed"] = True
(root / ".cache/normal-check/season-redis-million.json").write_text(json.dumps(result, indent=2) + "\n")
print(json.dumps(result))
