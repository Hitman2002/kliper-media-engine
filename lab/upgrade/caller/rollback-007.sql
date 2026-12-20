-- Coordinated rollback of migration 007 (Caller lab profile) to the 006 schema. NOT a migration:
-- it lives outside control_plane/migrations so that migrate never applies it.
--
-- 007 only replaced lifecycle.authority_state (same signature, same privileges) and added one row to
-- schema_migrations. It changed no table, so no data is dropped or rewritten. This script restores the
-- 005 body and removes the 007 row, in one transaction, and refuses unless the slot is quiet:
--   * no runtime lease, no queued, claimed or running operation;
--   * no Caller snapshot, unless the operator acknowledges the exact count first:
--       SET kliper.rollback_007_ack = '<count>';
--     The snapshots are kept (immutable history). After rollback the 006 code never starts them.
-- Run as the database owner role of the lab, after the application is back on the 006 code or while
-- the services are stopped, never while the Caller unit runs. Verify with check_readiness on 006 code.
BEGIN;
SET LOCAL ROLE kl_owner;
SET LOCAL search_path = public, pg_temp;
SELECT pg_advisory_xact_lock(1263292240, 1);
DO $check$
DECLARE callers bigint; ack text := current_setting('kliper.rollback_007_ack', true);
BEGIN
 IF NOT EXISTS (SELECT FROM schema_migrations WHERE version = '007_caller_profile.sql') THEN
  RAISE EXCEPTION 'migration 007 is not installed';
 END IF;
 IF EXISTS (SELECT FROM schema_migrations WHERE version > '007_caller_profile.sql') THEN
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

DELETE FROM schema_migrations WHERE version = '007_caller_profile.sql';
COMMIT;
