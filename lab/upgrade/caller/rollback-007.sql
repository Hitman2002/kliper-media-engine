-- Coordinated rollback of migration 007 (Caller lab profile) to the 006 schema. NOT a migration:
-- it lives outside control_plane/migrations so that migrate never applies it.
--
-- 007 only replaced lifecycle.authority_state (same signature, same privileges) and added one row to
-- schema_migrations. It changed no table, so no data is dropped or rewritten.
--
-- LOCK PROTOCOL (one order everywhere: migration lock first, lifecycle lock second, never reversed):
--   (1263292240,1) serializes migrate and rollback, (1263292240,2) is the lifecycle lock that every
--   lifecycle writer takes (save_config, enqueue_operation, register_worker, claim, certify_*).
--   migrate() and this script take 1 then 2 and keep both until COMMIT. So: an operation that is already
--   in flight finishes first and is seen by the checks, and no new one can start until the database is
--   already back on 006. Nobody takes 1 while holding 2, so there is no cycle and no deadlock.
--
-- AFTER THE LOCK IS RELEASED: a waiting writer now runs against 006. The trigger created below refuses
-- any snapshot of mode "caller" while 007 is not installed, so a waiting Start of a Caller channel fails
-- instead of leaving a Caller snapshot in a 006 database. A waiting Stop or other ordinary operation is
-- valid on 006 and proceeds. After a roll-forward (migrate) the trigger permits Caller snapshots again.
--
-- The script refuses unless the slot is quiet, checked after both locks and again right before COMMIT:
--   * no runtime lease, no queued, claimed or running operation;
--   * no Caller snapshot, unless the operator acknowledges the exact count first:
--       SET kliper.rollback_007_ack = '<count>';
--     The snapshots are kept (immutable history). After rollback the 006 code never starts them.
-- Run as the database owner role of the lab, with the supervisor stopped (see the rollback plan).
-- ISOLATION: READ COMMITTED is requested explicitly and asserted in both checks. Under REPEATABLE READ or
-- SERIALIZABLE the snapshot is taken before the lock wait, so a writer that committed while this script
-- waited would stay invisible to the quiet checks. Do not run this script inside an already open transaction.
BEGIN ISOLATION LEVEL READ COMMITTED;
SET LOCAL ROLE kl_owner;
SET LOCAL search_path = public, pg_temp;
SELECT pg_advisory_xact_lock(1263292240, 1);
SELECT pg_advisory_xact_lock(1263292240, 2);
DO $check$
DECLARE callers bigint; ack text := current_setting('kliper.rollback_007_ack', true);
BEGIN
 IF current_setting('transaction_isolation') <> 'read committed' THEN
  RAISE EXCEPTION 'the rollback must run in READ COMMITTED, not %', current_setting('transaction_isolation');
 END IF;
 IF NOT EXISTS (SELECT FROM public.schema_migrations WHERE version = '007_caller_profile.sql') THEN
  RAISE EXCEPTION 'migration 007 is not installed';
 END IF;
 IF EXISTS (SELECT FROM public.schema_migrations WHERE version > '007_caller_profile.sql') THEN
  RAISE EXCEPTION 'a migration newer than 007 is installed, roll that back first';
 END IF;
 IF EXISTS (SELECT FROM lifecycle.runtime WHERE runtime_generation IS NOT NULL) THEN
  RAISE EXCEPTION 'a runtime lease exists, stop the slot and certify the exit first';
 END IF;
 IF EXISTS (SELECT FROM lifecycle.operations WHERE state IN ('queued','claimed','running')) THEN
  RAISE EXCEPTION 'an operation is not finished';
 END IF;
 SELECT count(*) INTO callers FROM lifecycle.snapshots WHERE configuration->>'mode' = 'caller';
 IF callers > 0 AND ack IS DISTINCT FROM callers::text THEN
  RAISE EXCEPTION 'caller snapshots exist (%), set kliper.rollback_007_ack to that count to keep them as history', callers;
 END IF;
END $check$;

CREATE OR REPLACE FUNCTION lifecycle.authority_state(ch uuid) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT jsonb_build_object('channel',s.channel,'slot',s.slot,'operation',s.current_op,
   'generation',s.generation,'boot',h.boot,'epoch',h.epoch,'fence',a.token,
   'action',a.action,'state',a.state,'desired',s.desired_state,'target',a.target_generation,
   'runtime',s.runtime_generation,'origin',s.runtime_op,'prior_boot',s.runtime_boot,
   'revision',s.runtime_revision,'quarantine',s.quarantine_reason,
   'eligible',EXISTS(SELECT FROM lifecycle.snapshots x WHERE x.channel=ch AND x.generation=s.runtime_generation
      AND x.ciphertext IS NULL AND x.configuration @> '{"enabled":true,"mode":"listener","bind_host":"127.0.0.1","bind_port":12020,"stream_id_policy":"disabled","allowed_cidrs":["127.0.0.1/32"]}'::jsonb
      AND jsonb_array_length(x.configuration->'allowed_cidrs')=1))
 FROM lifecycle.runtime s JOIN lifecycle.host h ON h.singleton
 LEFT JOIN lifecycle.operations a ON a.id=s.current_op
 WHERE s.channel=ch AND EXISTS(SELECT FROM pg_catalog.pg_locks
    WHERE pid=h.backend AND locktype='advisory' AND classid=1263292240 AND objid=3
    AND objsubid=2 AND granted AND mode='ExclusiveLock' AND database=(SELECT oid FROM pg_database WHERE datname=current_database()))
 AND (a.state NOT IN ('claimed','running') OR a.id IS NULL OR (a.epoch=h.epoch AND a.boot=h.boot))
$$;

-- Guard for writers that wait on the lifecycle lock and run after this commit.
CREATE OR REPLACE FUNCTION lifecycle.caller_profile_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $g$
BEGIN
 -- A REPEATABLE READ or SERIALIZABLE writer took its snapshot before it waited for the lifecycle lock,
 -- so it cannot see that the rollback committed meanwhile. Refuse instead of trusting a stale view.
 IF NEW.configuration->>'mode' = 'caller'
    AND current_setting('transaction_isolation') <> 'read committed' THEN
  RAISE EXCEPTION 'caller snapshots require READ COMMITTED, not %', current_setting('transaction_isolation');
 END IF;
 IF NEW.configuration->>'mode' = 'caller'
    AND NOT EXISTS (SELECT FROM public.schema_migrations WHERE version = '007_caller_profile.sql') THEN
  RAISE EXCEPTION 'caller profile is not installed (schema is at 006)';
 END IF;
 RETURN NEW;
END $g$;
REVOKE ALL ON FUNCTION lifecycle.caller_profile_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS caller_profile_guard ON lifecycle.snapshots;
CREATE TRIGGER caller_profile_guard BEFORE INSERT ON lifecycle.snapshots
 FOR EACH ROW EXECUTE FUNCTION lifecycle.caller_profile_guard();

-- Last look, still holding both locks, immediately before the registry row goes and COMMIT.
DO $final$
DECLARE callers bigint; ack text := current_setting('kliper.rollback_007_ack', true);
BEGIN
 IF current_setting('transaction_isolation') <> 'read committed' THEN
  RAISE EXCEPTION 'the rollback must run in READ COMMITTED, not %', current_setting('transaction_isolation');
 END IF;
 IF NOT EXISTS (SELECT FROM public.schema_migrations WHERE version = '007_caller_profile.sql') THEN
  RAISE EXCEPTION 'migration 007 is not installed';
 END IF;
 IF EXISTS (SELECT FROM public.schema_migrations WHERE version > '007_caller_profile.sql') THEN
  RAISE EXCEPTION 'a migration newer than 007 is installed, roll that back first';
 END IF;
 IF EXISTS (SELECT FROM lifecycle.runtime WHERE runtime_generation IS NOT NULL) THEN
  RAISE EXCEPTION 'a runtime lease exists, stop the slot and certify the exit first';
 END IF;
 IF EXISTS (SELECT FROM lifecycle.operations WHERE state IN ('queued','claimed','running')) THEN
  RAISE EXCEPTION 'an operation is not finished';
 END IF;
 SELECT count(*) INTO callers FROM lifecycle.snapshots WHERE configuration->>'mode' = 'caller';
 IF callers > 0 AND ack IS DISTINCT FROM callers::text THEN
  RAISE EXCEPTION 'caller snapshots exist (%), set kliper.rollback_007_ack to that count to keep them as history', callers;
 END IF;
END $final$;
DELETE FROM public.schema_migrations WHERE version = '007_caller_profile.sql';
COMMIT;
