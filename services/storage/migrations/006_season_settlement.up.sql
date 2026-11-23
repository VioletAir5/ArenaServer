CREATE TABLE arena.season_close (
    board text COLLATE "C" PRIMARY KEY
        CHECK (board ~ '^[A-Za-z0-9_.:-]{1,128}$'),
    epoch arena.entity_id NOT NULL,
    reward_item_id arena.entity_id NOT NULL REFERENCES arena.item (item_id),
    reward_quantity bigint NOT NULL CHECK (reward_quantity > 0),
    reward_limit integer NOT NULL CHECK (reward_limit BETWEEN 0 AND 1000000),
    sealed_total integer CHECK (sealed_total BETWEEN 0 AND 1000000),
    imported integer NOT NULL DEFAULT 0,
    rewarded integer NOT NULL DEFAULT 0,
    settled_at timestamptz,
    CONSTRAINT season_close_progress_ck CHECK (
        imported BETWEEN 0 AND coalesce(sealed_total, 0)
        AND rewarded BETWEEN 0 AND least(imported, reward_limit)
        AND (rewarded = 0 OR imported = sealed_total)
    ),
    CONSTRAINT season_close_done_ck CHECK (
        (settled_at IS NOT NULL) = (
            sealed_total IS NOT NULL AND imported = sealed_total
            AND rewarded = least(reward_limit, sealed_total)
        )
        AND (settled_at IS NULL OR isfinite(settled_at))
    )
);

CREATE TABLE arena.season_standing (
    board text COLLATE "C" NOT NULL REFERENCES arena.season_close (board),
    ordinal integer NOT NULL CHECK (ordinal BETWEEN 1 AND 1000000),
    player_id arena.entity_id NOT NULL REFERENCES arena.player (player_id),
    score bigint NOT NULL CHECK (score BETWEEN -9007199254740991 AND 9007199254740991),
    CONSTRAINT season_standing_pk PRIMARY KEY (board, ordinal),
    CONSTRAINT season_standing_player_uq UNIQUE (board, player_id)
);
CREATE TRIGGER season_standing_guard
    BEFORE UPDATE OR DELETE ON arena.season_standing
    FOR EACH ROW EXECUTE FUNCTION arena.guard_reward_receipt();

CREATE TABLE arena.season_reward (
    board text COLLATE "C" NOT NULL,
    player_id arena.entity_id NOT NULL,
    credited_at timestamptz NOT NULL DEFAULT statement_timestamp() CHECK (isfinite(credited_at)),
    CONSTRAINT season_reward_pk PRIMARY KEY (board, player_id),
    CONSTRAINT season_reward_standing_fk FOREIGN KEY (board, player_id)
        REFERENCES arena.season_standing (board, player_id)
);
CREATE TRIGGER season_reward_guard
    BEFORE UPDATE OR DELETE ON arena.season_reward
    FOR EACH ROW EXECUTE FUNCTION arena.guard_reward_receipt();
