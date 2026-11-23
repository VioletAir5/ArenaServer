"""Durable rank import and season reward transactions."""

from dataclasses import dataclass, replace
import re

from .repositories import _integer
from .transactions import StorageError


MAX_MEMBERS = 1_000_000
MAX_BATCH = 100
_MAX_ID = (1 << 64) - 1
_MAX_SCORE = (1 << 53) - 1
_MAX_BALANCE = (1 << 63) - 1


@dataclass(frozen=True, slots=True)
class SeasonTerms:
    """The immutable identity and reward policy of one board close."""

    board: str
    epoch: int
    item_id: int
    quantity: int
    reward_limit: int

    def __post_init__(self):
        if not isinstance(self.board, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", self.board):
            raise StorageError("invalid_request")
        _integer(self.epoch, 1, _MAX_ID)
        _integer(self.item_id, 1, _MAX_ID)
        _integer(self.quantity, 1, _MAX_BALANCE)
        _integer(self.reward_limit, 0, MAX_MEMBERS)


@dataclass(frozen=True, slots=True)
class SeasonProgress:
    """The last committed position in ranking import and reward issuance."""

    total: int | None
    imported: int
    rewarded: int
    last_member: tuple[int, int] | None
    complete: bool


def _rank(row):
    player, score = row
    return score, player


def _validate_rows(rows):
    if not isinstance(rows, tuple) or not 1 <= len(rows) <= MAX_BATCH:
        raise StorageError("invalid_request")
    for row in rows:
        if not isinstance(row, tuple) or len(row) != 2:
            raise StorageError("invalid_request")
        _integer(row[0], 1, _MAX_ID)
        _integer(row[1], -_MAX_SCORE, _MAX_SCORE)
    if (len({player for player, _ in rows}) != len(rows)
            or any(_rank(a) <= _rank(b) for a, b in zip(rows, rows[1:]))):
        raise StorageError("invalid_request")


class SeasonRepository:
    """One transaction-scoped owner of standings and season reward receipts."""

    def __init__(self, session):
        self._session = session

    @staticmethod
    def _progress(cursor, terms, *, lock):
        query = """
            SELECT s.epoch, s.reward_item_id, s.reward_quantity, s.reward_limit,
                s.sealed_total, s.imported, s.rewarded, s.settled_at IS NOT NULL,
                standing.player_id, standing.score
            FROM arena.season_close AS s
            LEFT JOIN arena.season_standing AS standing
              ON standing.board = s.board AND standing.ordinal = s.imported
            WHERE s.board = %s
        """
        if lock:
            query += " FOR UPDATE OF s"
        cursor.execute(query, (terms.board,))
        row = cursor.fetchone()
        if row is None:
            return None
        if tuple(map(int, row[:4])) != (terms.epoch, terms.item_id, terms.quantity, terms.reward_limit):
            raise StorageError("idempotency_conflict")
        total, imported, rewarded, complete, player, score = row[4:]
        if (player is None) != (imported == 0):
            raise StorageError("invalid_data")
        member = (int(player), score) if player is not None else None
        return SeasonProgress(total, imported, rewarded, member, complete)

    def begin(self, terms):
        """Reserve a season identity and reuse its existing progress on retry."""
        with self._session.connection().cursor() as cursor:
            progress = self._progress(cursor, terms, lock=False)
            if progress is not None:
                return progress
            cursor.execute("""
                INSERT INTO arena.season_close
                    (board, epoch, reward_item_id, reward_quantity, reward_limit)
                VALUES (%s, %s, %s, %s, %s) ON CONFLICT (board) DO NOTHING
            """, (terms.board, terms.epoch, terms.item_id, terms.quantity, terms.reward_limit))
            return self._require_progress(cursor, terms)

    def _require_progress(self, cursor, terms):
        progress = self._progress(cursor, terms, lock=True)
        if progress is None:
            raise StorageError("not_found")
        return progress

    def seal(self, terms, total):
        """Pin the Redis freeze cardinality before accepting any ranking rows."""
        _integer(total, 0, MAX_MEMBERS)
        with self._session.connection().cursor() as cursor:
            state = self._require_progress(cursor, terms)
            if state.total is not None:
                if state.total != total:
                    raise StorageError("idempotency_conflict")
                return state
            cursor.execute("""
                UPDATE arena.season_close SET sealed_total = %s,
                    settled_at = CASE WHEN %s THEN statement_timestamp() END
                WHERE board = %s
            """, (total, total == 0, terms.board))
            return replace(state, total=total, complete=total == 0)

    def append_page(self, terms, total, offset, rows):
        """Confirm an overlapping committed prefix and atomically append new ranks."""
        _integer(total, 1, MAX_MEMBERS)
        _integer(offset, 0, total - 1)
        _validate_rows(rows)
        end = _integer(offset + len(rows), 1, total)
        with self._session.connection().cursor() as cursor:
            state = self._require_progress(cursor, terms)
            if state.total != total or offset > state.imported:
                raise StorageError("idempotency_conflict")
            overlap = min(state.imported - offset, len(rows))
            if overlap:
                cursor.execute("""
                    SELECT player_id, score FROM arena.season_standing
                    WHERE board = %s AND ordinal > %s AND ordinal <= %s ORDER BY ordinal
                """, (terms.board, offset, offset + overlap))
                existing = tuple((int(player), score) for player, score in cursor.fetchall())
                if existing != rows[:overlap]:
                    raise StorageError("idempotency_conflict")
            fresh = rows[overlap:]
            if not fresh:
                return state
            if state.last_member and _rank(state.last_member) <= _rank(fresh[0]):
                raise StorageError("invalid_request")
            players, scores = zip(*fresh)
            cursor.execute("""
                INSERT INTO arena.season_standing (board, ordinal, player_id, score)
                SELECT %s, %s + entry.sequence, entry.player_id, entry.score
                FROM unnest(%s::numeric[], %s::bigint[]) WITH ORDINALITY
                    AS entry(player_id, score, sequence)
            """, (terms.board, state.imported, list(players), list(scores)))
            done = end == total and terms.reward_limit == 0
            cursor.execute("""
                UPDATE arena.season_close SET imported = %s,
                    settled_at = CASE WHEN %s THEN statement_timestamp() END
                WHERE board = %s
            """, (end, done, terms.board))
            return replace(state, imported=end, last_member=fresh[-1], complete=done)

    def grant_next(self, terms, limit):
        """Credit the next ranks once and commit their receipts and progress together."""
        _integer(limit, 1, MAX_BATCH)
        with self._session.connection().cursor() as cursor:
            state = self._require_progress(cursor, terms)
            if state.complete:
                return state
            if state.imported != state.total:
                raise StorageError("season_import_incomplete")
            eligible = min(state.total, terms.reward_limit)
            end = min(state.rewarded + limit, eligible)
            # Inventory row acquisition follows the same player/item order as transfers.
            cursor.execute("""
                WITH issued AS (
                    INSERT INTO arena.season_reward (board, player_id)
                    SELECT board, player_id FROM arena.season_standing
                    WHERE board = %s AND ordinal > %s AND ordinal <= %s
                    RETURNING player_id
                )
                INSERT INTO arena.inventory AS inventory (player_id, item_id, quantity, revision)
                SELECT player_id, %s, %s, 1 FROM issued ORDER BY player_id
                ON CONFLICT (player_id, item_id) DO UPDATE SET
                    quantity = inventory.quantity + excluded.quantity,
                    revision = inventory.revision + 1, updated_at = statement_timestamp()
                WHERE inventory.quantity <= %s AND inventory.revision < %s
            """, (terms.board, state.rewarded, end, terms.item_id, terms.quantity,
                  _MAX_BALANCE - terms.quantity, _MAX_BALANCE))
            if cursor.rowcount != end - state.rewarded:
                raise StorageError("season_credit_conflict")
            done = end == eligible
            cursor.execute("""
                UPDATE arena.season_close SET rewarded = %s,
                    settled_at = CASE WHEN %s THEN statement_timestamp() END
                WHERE board = %s
            """, (end, done, terms.board))
            return replace(state, rewarded=end, complete=done)
