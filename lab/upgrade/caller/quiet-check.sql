-- Read-only quiet check for the package 3 preparation and for the rollback. It does not use the API, the
-- supervisor or any readiness endpoint, so it also works while they are stopped or NOT READY.
-- Run as the database owner role of the lab. It changes nothing: the transaction is READ ONLY.
-- It raises on the first condition that is not met. A clean run prints one row "quiet".
--
--   * every lifecycle writer is finished: no other session of kl_api, kl_supervisor or kl_migrator,
--     no session idle in a transaction, no advisory lock of the lifecycle class held or awaited;
--   * no runtime lease, no queued, claimed or running operation.
-- Packages, nft profile, units and artifact hashes are checked by the shell steps of the plan, not here.
BEGIN ISOLATION LEVEL READ COMMITTED READ ONLY;
DO $quiet$
DECLARE n bigint;
BEGIN
 IF current_setting('transaction_isolation') <> 'read committed' THEN
  RAISE EXCEPTION 'the check must run in READ COMMITTED, not %', current_setting('transaction_isolation');
 END IF;
 SELECT count(*) INTO n FROM pg_stat_activity
  WHERE datname = current_database() AND pid <> pg_backend_pid()
    AND (usename IN ('kl_api', 'kl_supervisor', 'kl_migrator') OR state LIKE 'idle in transaction%');
 IF n > 0 THEN RAISE EXCEPTION '% writer session(s) are still connected', n; END IF;
 SELECT count(*) INTO n FROM pg_locks WHERE locktype = 'advisory' AND classid = 1263292240;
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
