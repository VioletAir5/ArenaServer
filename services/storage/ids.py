"""Durable ID block reservation owned by the storage transaction."""
from .repositories import _integer
from .transactions import StorageError


_MATCH_ID_LIMIT = 1 << 63


class IdRepository:
    """Reserve disjoint positive signed-63-bit match ID ranges atomically."""
    def __init__(self, session):
        self._session = session

    def reserve(self, count):
        connection = self._session.connection()
        _integer(count, 1, 1024)
        with connection.cursor() as cursor:
            cursor.execute("SELECT next_id FROM arena.runtime_ids WHERE namespace='match' FOR UPDATE")
            row = cursor.fetchone()
            if row is None:
                raise StorageError("id_exhausted")
            cursor.execute("SELECT coalesce(max(match_id),0)+1 FROM arena.game_match WHERE match_id<%s",
                           (_MATCH_ID_LIMIT,))
            first = max(int(row[0]), int(cursor.fetchone()[0]))
            if first > _MATCH_ID_LIMIT - count:
                raise StorageError("id_exhausted")

            # New results use the match ID as their settlement ID. Legacy rows
            # may own that key for a different match, even above the match watermark.
            cursor.execute("SELECT settlement_id FROM arena.settlement "
                           "WHERE settlement_id >= %s AND settlement_id < %s ORDER BY settlement_id LIMIT 1",
                           (first, first + count))
            collision = cursor.fetchone()
            if collision is not None:
                # Find the earliest contiguous block after the collision. A
                # sparse high legacy ID must not force the cursor past free IDs.
                cursor.execute("""
                    SELECT occupied + 1
                    FROM (
                        SELECT settlement_id AS occupied,
                               lead(settlement_id, 1, %s::numeric) OVER (ORDER BY settlement_id) AS successor
                        FROM arena.settlement
                        WHERE settlement_id >= %s AND settlement_id < %s
                    ) AS existing
                    WHERE successor - occupied > %s
                    ORDER BY occupied
                    LIMIT 1
                """, (_MATCH_ID_LIMIT, collision[0], _MATCH_ID_LIMIT, count))
                gap = cursor.fetchone()
                if gap is None:
                    raise StorageError("id_exhausted")
                first = int(gap[0])
            cursor.execute("UPDATE arena.runtime_ids SET next_id=%s WHERE namespace='match'",
                           (first+count,))
            return first, first+count-1
