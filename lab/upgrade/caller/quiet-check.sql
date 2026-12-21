-- Read-only quiet check for the package 3 preparation and for the rollback. It does not use the API, the
-- supervisor or any readiness endpoint, so it also works while they are stopped or NOT READY.
-- RUN AS: the PostgreSQL superuser through the local socket, exactly as lab/upgrade/upgrade.sh does
-- (runuser -u postgres -- psql ... -h /run/kl-pg -p 55432 kliper), or as a role that is a member of
-- pg_read_all_stats. kl_owner and the application roles are NOT suitable: PostgreSQL then hides the state of
-- other users' sessions, so "idle in a transaction" would silently never be seen. The script refuses to run in
-- that case instead of passing. It also refuses when any foreign session reports a state other than idle,
-- active or idle in transaction (Q-1: 'disabled', NULL, unrecognised), because then an open transaction
-- cannot be excluded. It changes nothing: the transaction is READ ONLY.
--
-- TWO MODES, so that the check never contradicts the state it is run in:
--   SET kliper.quiet_mode = 'running';  -- BEFORE the writers are stopped (plan step 1, dry run).
--       The one expected supervisor session (kl_supervisor, holding its session lock 3) and kl_api
--       sessions are allowed, but never idle in a transaction, and lifecycle locks 1 and 2 must be free.
--       Passing proves the slot is idle, NOT that the writers are gone. It authorizes only the stop.
--   (default) 'strict'                  -- AFTER the writers are stopped (plan steps 2 and 7).
--       No kl_api, kl_supervisor or kl_migrator session at all and no lifecycle lock of any kind.
--       Only this mode authorizes the rollback.
-- It raises on the first condition that is not met. A clean run prints one row "quiet".
--
--   * every lifecycle writer is finished: no other session of kl_api, kl_supervisor or kl_migrator,
--     no session idle in a transaction, no advisory lock of the lifecycle class held or awaited;
--   * no runtime lease, no queued, claimed or running operation.
-- Packages, nft profile, units and artifact hashes are checked by the shell steps of the plan, not here.
BEGIN ISOLATION LEVEL READ COMMITTED READ ONLY;
DO $quiet$
DECLARE n bigint; qmode text := coalesce(nullif(current_setting('kliper.quiet_mode', true), ''), 'strict');
BEGIN
 IF current_setting('transaction_isolation') <> 'read committed' THEN
  RAISE EXCEPTION 'the check must run in READ COMMITTED, not %', current_setting('transaction_isolation');
 END IF;
 IF NOT pg_has_role(current_user, 'pg_read_all_stats', 'member') THEN
  RAISE EXCEPTION 'run as the PostgreSQL superuser or a pg_read_all_stats member, not as %: session states would be hidden', current_user;
 END IF;
 -- Q-1: only two states prove anything about a foreign session: 'idle' and 'active' (and the two
 -- "idle in transaction" forms, refused by their own check below). Everything else, in every database, is
 -- refused: NULL (hidden), 'disabled' (track_activities is off for that session, so PostgreSQL does not say
 -- whether a transaction is open), 'fastpath function call' and any state a later PostgreSQL release adds.
 SELECT count(*) INTO n FROM pg_stat_activity
  WHERE backend_type = 'client backend' AND pid <> pg_backend_pid()
    AND (state IS NULL OR state NOT IN ('idle', 'active', 'idle in transaction', 'idle in transaction (aborted)'));
 IF n > 0 THEN
  RAISE EXCEPTION '% session(s) have a state that is not reliably known (NULL, disabled or unrecognised): the check cannot prove the slot is quiet', n;
 END IF;
 IF qmode NOT IN ('strict', 'running') THEN
  RAISE EXCEPTION 'kliper.quiet_mode must be strict or running, not %', qmode;
 END IF;
 SELECT count(*) INTO n FROM pg_stat_activity
  WHERE datname = current_database() AND pid <> pg_backend_pid() AND state LIKE 'idle in transaction%';
 IF n > 0 THEN RAISE EXCEPTION '% session(s) are idle in a transaction', n; END IF;
 SELECT count(*) INTO n FROM pg_stat_activity
  WHERE datname = current_database() AND pid <> pg_backend_pid()
    AND (usename = 'kl_migrator' OR (qmode = 'strict' AND usename IN ('kl_api', 'kl_supervisor')));
 IF n > 0 THEN RAISE EXCEPTION '% writer session(s) are still connected', n; END IF;
 SELECT count(*) INTO n FROM pg_stat_activity
  WHERE datname = current_database() AND usename = 'kl_supervisor';
 IF qmode = 'running' AND n > 1 THEN RAISE EXCEPTION '% supervisor sessions, expected at most one', n; END IF;
 SELECT count(*) INTO n FROM pg_locks WHERE locktype = 'advisory' AND classid = 1263292240
  AND (qmode = 'strict' OR objid IN (1, 2) OR NOT granted);
 IF n > 0 THEN RAISE EXCEPTION '% lifecycle advisory lock(s) are held or awaited', n; END IF;
 IF EXISTS (SELECT FROM lifecycle.runtime WHERE runtime_generation IS NOT NULL) THEN
  RAISE EXCEPTION 'a runtime lease exists';
 END IF;
 IF EXISTS (SELECT FROM lifecycle.operations WHERE state IN ('queued', 'claimed', 'running')) THEN
  RAISE EXCEPTION 'an operation is not finished';
 END IF;
END $quiet$;
SELECT 'quiet' AS result;
COMMIT;
