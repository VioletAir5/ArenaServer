-- Retain the receipt proof while any corresponding inventory credit exists.
LOCK TABLE arena.season_close, arena.season_standing, arena.season_reward
    IN ACCESS EXCLUSIVE MODE;
DO $season_down$
BEGIN
    IF EXISTS (SELECT 1 FROM arena.season_reward) THEN
        RAISE EXCEPTION 'cannot roll back season settlements with committed rewards'
            USING ERRCODE = '23514';
    END IF;
END;
$season_down$;
DROP TABLE arena.season_reward;
DROP TABLE arena.season_standing;
DROP TABLE arena.season_close;
