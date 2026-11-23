"""Resume a season close through Storage-owned Redis and PostgreSQL boundaries."""

import argparse
import asyncio
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys

from .database import Database
from .migrate import MigrationError, connection_environment
from .redis_store import CacheError, RedisStore, SeasonCursor
from .repositories import _integer
from .seasons import MAX_BATCH, MAX_MEMBERS, SeasonTerms
from .transactions import StorageError


async def settle_season(database, redis, terms, *, page_size=100, max_steps=20_001):
    """Seal the leaderboard and advance a bounded number of committed batches.

    PostgreSQL owns the resume position. After importing the last standing,
    reward transactions can finish using the persisted order alone.
    """
    _integer(page_size, 1, MAX_BATCH)
    _integer(max_steps, 1, 30_000)

    async def transact(operation):
        result = await asyncio.to_thread(database.run, lambda work: operation(work.seasons))
        return result.value

    state = await transact(lambda seasons: seasons.begin(terms))
    for _ in range(max_steps):
        if state.complete:
            break
        if state.total is None:
            total = await redis.freeze_season(terms.board, terms.epoch)
            state = await transact(lambda seasons: seasons.seal(terms, total))
        elif state.imported < state.total:
            cursor = (None if state.last_member is None else
                      SeasonCursor(terms.board, terms.epoch, state.last_member[0]))
            page = await redis.season_page(terms.board, terms.epoch, cursor=cursor, count=page_size)
            if page.offset != state.imported or page.total != state.total or not page.rows:
                raise StorageError("season_snapshot_changed")
            state = await transact(lambda seasons: seasons.append_page(
                terms, page.total, page.offset, page.rows))
        else:
            state = await transact(lambda seasons: seasons.grant_next(terms, page_size))
    return state


async def _run(database, args, terms):
    redis = RedisStore(unix_socket_path=args.redis_socket, max_members=MAX_MEMBERS)
    try:
        return await settle_season(database, redis, terms,
                                   page_size=args.page_size, max_steps=args.max_steps)
    finally:
        await redis.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board", required=True)
    parser.add_argument("--epoch", required=True, type=int)
    parser.add_argument("--item-id", required=True, type=int)
    parser.add_argument("--quantity", required=True, type=int)
    parser.add_argument("--reward-limit", required=True, type=int)
    parser.add_argument("--redis-socket", required=True, type=Path)
    parser.add_argument("--page-size", type=int, default=100)
    parser.add_argument("--max-steps", type=int, default=20_001)
    args = parser.parse_args()

    try:
        if not args.redis_socket.is_absolute():
            raise ValueError("explicit Redis socket path required")
        terms = SeasonTerms(args.board, args.epoch, args.item_id, args.quantity, args.reward_limit)
        environment = connection_environment()
        for name in ("PGSERVICE", "PGSERVICEFILE", "PGHOSTADDR"):
            os.environ.pop(name, None)
        with Database(kwargs=dict(host=environment["PGHOST"], dbname=environment["PGDATABASE"],
                                  user=environment["PGUSER"], port=int(environment.get("PGPORT", "5432")),
                                  connect_timeout=int(environment["PGCONNECT_TIMEOUT"]),
                                  application_name="arena-season-close"),
                      max_size=1, max_waiting=1) as database:
            state = asyncio.run(_run(database, args, terms))
    except (StorageError, CacheError) as error:
        print(json.dumps(dict(state="failed", category=error.category)), file=sys.stderr)
        return 1
    except (KeyError, OSError, ValueError, MigrationError):
        print(json.dumps(dict(state="failed", category="invalid_configuration")), file=sys.stderr)
        return 1

    print(json.dumps(dict(board=terms.board, epoch=terms.epoch, **asdict(state))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
