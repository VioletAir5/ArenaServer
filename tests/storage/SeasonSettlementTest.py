#!/usr/bin/env python3
"""Normal season settlement acceptance against private Redis and PostgreSQL."""

import argparse
import asyncio
import json
from pathlib import Path
import subprocess
import sys

from RedisCacheTest import RedisProcess
from StorageMigrationTest import Acceptance as MigrationAcceptance, Cluster, require, run
from storage_cases import DIGEST

sys.dont_write_bytecode = True
BOARD = "ranked:day55"
EPOCH = (1 << 64) - 1
EXTRA_PLAYERS = range(1000, 1253)
PLAYERS = (42, 43, 44, EPOCH, *EXTRA_PLAYERS)
PAGE_SIZE = 17
REWARD_QUANTITY = 3


def connection_settings(cluster):
    return dict(host=str(cluster.socket), dbname="arena_migration_test", port=5432,
                user="arena_test", application_name="arena-season-test")


def seed(cluster, params, storage, connect):
    cluster.sql((storage / "fixtures/seed.sql").read_text(), single=True)
    with connect(**params) as connection, connection.cursor() as cursor:
        cursor.executemany("""
            INSERT INTO arena.account(account_id, account_name, password_digest)
            VALUES (%s, %s, %s)
        """, [(player, f"season_{player}", DIGEST.strip("'")) for player in EXTRA_PLAYERS])
        cursor.executemany("""
            INSERT INTO arena.player(player_id, account_id, display_name)
            VALUES (%s, %s, %s)
        """, [(player, player, f"Season player {player}") for player in EXTRA_PLAYERS])


async def populate(process, projected):
    from services.storage.redis_store import RedisStore
    store = RedisStore(unix_socket_path=process.socket, max_members=1_000_000, max_batch=512)
    try:
        await store.put_season_scores(BOARD, projected)
    finally:
        await store.close()


def cli(cluster, args, process, steps, *, quantity=REWARD_QUANTITY, exit_code=0):
    result = subprocess.run(
        [sys.executable, "-B", "-m", "services.storage.settle_season",
         "--board", BOARD, "--epoch", str(EPOCH), "--item-id", "1",
         "--quantity", str(quantity), "--reward-limit", str(len(PLAYERS)),
         "--redis-socket", str(process.socket), "--page-size", str(PAGE_SIZE),
         "--max-steps", str(steps)], cwd=args.repository_root,
        env=cluster.environment(), text=True, capture_output=True, timeout=40)
    require(result.returncode == exit_code, f"season CLI exit {result.returncode}: {result.stderr}")
    return json.loads(result.stderr if exit_code else result.stdout)


async def repeat_close(process, database, terms):
    from services.storage.redis_store import CacheError, RedisStore
    from services.storage.settle_season import settle_season
    store = RedisStore(unix_socket_path=process.socket, max_members=1_000_000, max_connections=8)
    try:
        try:
            await store.put_season_scores(BOARD, ((42, 99_999),))
        except CacheError as error:
            require(error.category == "season_frozen", "wrong frozen mutation result")
        else:
            raise AssertionError("Redis accepted a post-freeze update")
        gate = asyncio.Semaphore(8)
        async def one(index):
            async with gate:
                return await settle_season(database, store, terms,
                                           page_size=(PAGE_SIZE if index % 2 else 23))
        states = await asyncio.gather(*(one(index) for index in range(100)))
        require(all(state.complete and state.total == state.imported == state.rewarded == len(PLAYERS)
                    for state in states), "concurrent season retries did not converge")
    finally:
        await store.close()
        require(store.stats["active_operations"] == 0, "retained Redis commands")


async def empty_and_unrewarded(process, database):
    from services.storage.redis_store import RedisStore
    from services.storage.seasons import SeasonTerms
    from services.storage.settle_season import settle_season

    store = RedisStore(unix_socket_path=process.socket)
    try:
        empty = await settle_season(database, store, SeasonTerms("empty", 1, 1, 3, 10))
        require(empty.complete and empty.total == 0 and empty.rewarded == 0,
                "empty season should settle at freeze")
        await store.put_season_scores("archive", ((42, 7), (43, 7)))
        archive = await settle_season(database, store, SeasonTerms("archive", 2, 1, 3, 0))
        require(archive.complete and archive.imported == 2 and archive.rewarded == 0,
                "unrewarded archive should finish after importing its last page")
    finally:
        await store.close()


def exercise(args, cluster, redis_process):
    import psycopg
    from services.storage.database import Database
    from services.storage.seasons import SeasonTerms

    acceptance = MigrationAcceptance(args, cluster)
    empty = acceptance.schema(), acceptance.catalog()
    acceptance.migrate("up", changed=True, version=6)
    migrated = acceptance.schema(), acceptance.catalog()
    acceptance.migrate("down", changed=True)
    require((acceptance.schema(), acceptance.catalog()) == empty,
            "fresh migration rollback changed the original schema")
    acceptance.migrate("up", changed=True, version=6)
    require((acceptance.schema(), acceptance.catalog()) == migrated,
            "migration reapply changed the reviewed schema")

    params = connection_settings(cluster)
    storage = args.repository_root / "services/storage"
    seed(cluster, params, storage, psycopg.connect)
    projected = tuple((player, (index % 4) - 2) for index, player in enumerate(PLAYERS))
    expected = tuple(sorted(projected, key=lambda row: (row[1], row[0]), reverse=True))
    asyncio.run(populate(redis_process, projected))

    with psycopg.connect(**params, autocommit=True) as connection:
        def quantities():
            return {(int(player), int(item)): (quantity, revision)
                    for player, item, quantity, revision in connection.execute(
                        "SELECT player_id, item_id, quantity, revision FROM arena.inventory").fetchall()}
        before = quantities()
        first = cli(cluster, args, redis_process, 5)
        require(first["total"] == len(PLAYERS) and first["imported"] == 68
                and first["rewarded"] == 0 and not first["complete"] and quantities() == before,
                "first checkpoint credited inventory before importing all ranks")
        second = cli(cluster, args, redis_process, 13)
        require(second["imported"] == len(PLAYERS) and second["rewarded"] == PAGE_SIZE
                and not second["complete"], "new process did not resume the expected reward prefix")

        terms = SeasonTerms(BOARD, EPOCH, 1, REWARD_QUANTITY, len(PLAYERS))
        with Database(kwargs=params, max_size=8, max_waiting=16, acquire_timeout=3) as database:
            asyncio.run(repeat_close(redis_process, database, terms))
            asyncio.run(empty_and_unrewarded(redis_process, database))
            require(database.stats["checked_out"] == 0, "season worker retained a pool loan")
        final = cli(cluster, args, redis_process, 1)
        require(final["complete"] and final["rewarded"] == len(PLAYERS), "final CLI replay changed progress")
        denied = cli(cluster, args, redis_process, 1, quantity=4, exit_code=1)
        require(denied["category"] == "idempotency_conflict", "same epoch allowed different reward terms")

        standings = tuple((int(player), score) for player, score in connection.execute("""
            SELECT player_id, score FROM arena.season_standing
            WHERE board = %s ORDER BY ordinal
        """, (BOARD,)).fetchall())
        require(standings == expected, "PostgreSQL ranking differed from the frozen order")
        actual_receipts = connection.execute("""
            SELECT player_id FROM arena.season_reward WHERE board = %s ORDER BY player_id
        """, (BOARD,)).fetchall()
        require(tuple(int(player) for player, in actual_receipts) == tuple(sorted(PLAYERS)),
                "season receipt coverage is incomplete")
        once = dict(before)
        for player in PLAYERS:
            quantity, revision = once.get((player, 1), (0, 0))
            once[(player, 1)] = (quantity + REWARD_QUANTITY, revision + 1)
        require(quantities() == once, "inventory quantity or revision changed more than once")
        inactive = connection.execute("""
            SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()
              AND application_name IN ('arena-season-test', 'arena-season-close')
              AND state LIKE 'idle in transaction%'
        """).fetchone()[0]
        require(inactive == 0, "idle transaction remained")

    denied_down = acceptance.migrate("down", expected=2)
    require("23514" in denied_down.stderr, "rollback allowed deleting committed reward proofs")
    acceptance.migrate("status", changed=False, version=6)
    return dict(passed=True, migration_up_down_up=True, migration_head=6,
                real_cli_runs=4, resumed_checkpoints=[first, second], retry_calls=100,
                empty_and_unrewarded_cases=2,
                simultaneous_retry_limit=8, frozen_members=len(PLAYERS), ranking_matches=len(standings),
                reward_receipts=len(actual_receipts), duplicate_rewards=0,
                missing_rewards=0, maximum_uint64_checked=True, inventory_conserved_per_credit=True,
                committed_reward_down_refused=True, open_transactions=inactive)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository-root", type=Path, required=True)
    parser.add_argument("--pg-bin", type=Path, required=True)
    parser.add_argument("--pg-share", type=Path)
    parser.add_argument("--pg-lib", type=Path)
    parser.add_argument("--redis-server", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    args.repository_root = args.repository_root.resolve()
    sys.path.insert(0, str(args.repository_root))

    cluster, redis_process = Cluster(args), RedisProcess(args.redis_server)
    try:
        cluster.start()
        redis_process.start()
        report = exercise(args, cluster, redis_process)
    finally:
        try:
            redis_process.cleanup()
        finally:
            cluster.close()
    report["private_processes_cleaned"] = not cluster.root.exists() and not redis_process.path.exists()
    require(report["private_processes_cleaned"], "test services remained")
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
