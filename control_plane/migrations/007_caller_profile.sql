-- Caller lab profile. 001-006 stay immutable. The eligibility test of slot 01 is widened from the
-- one Listener snapshot to exactly two fixed lab snapshots: the unchanged Listener, or the Caller that
-- binds 127.0.0.1:12020 and dials the synthetic source at 127.0.0.1:12021. No other mode, host, port,
-- stream ID or secret becomes eligible. CREATE OR REPLACE keeps the 005 privileges and the signature.
CREATE OR REPLACE FUNCTION lifecycle.authority_state(ch uuid) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT jsonb_build_object('channel',s.channel,'slot',s.slot,'operation',s.current_op,
   'generation',s.generation,'boot',h.boot,'epoch',h.epoch,'fence',a.token,
   'action',a.action,'state',a.state,'desired',s.desired_state,'target',a.target_generation,
   'runtime',s.runtime_generation,'origin',s.runtime_op,'prior_boot',s.runtime_boot,
   'revision',s.runtime_revision,'quarantine',s.quarantine_reason,
   'eligible',EXISTS(SELECT FROM lifecycle.snapshots x WHERE x.channel=ch AND x.generation=s.runtime_generation
      AND x.ciphertext IS NULL AND (
        (x.configuration @> '{"enabled":true,"mode":"listener","bind_host":"127.0.0.1","bind_port":12020,"stream_id_policy":"disabled","allowed_cidrs":["127.0.0.1/32"]}'::jsonb
         AND jsonb_array_length(x.configuration->'allowed_cidrs')=1)
        OR (x.configuration @> '{"enabled":true,"mode":"caller","bind_host":"127.0.0.1","bind_port":12020,"remote_host":"127.0.0.1","remote_port":12021,"stream_id_policy":"disabled","allowed_cidrs":[]}'::jsonb
         AND jsonb_array_length(x.configuration->'allowed_cidrs')=0
         AND x.configuration->>'expected_stream_id' IS NULL AND x.configuration->>'outgoing_stream_id' IS NULL))))
 FROM lifecycle.runtime s JOIN lifecycle.host h ON h.singleton
 LEFT JOIN lifecycle.operations a ON a.id=s.current_op
 WHERE s.channel=ch AND EXISTS(SELECT FROM pg_catalog.pg_locks
    WHERE pid=h.backend AND locktype='advisory' AND classid=1263292240 AND objid=3
    AND objsubid=2 AND granted AND mode='ExclusiveLock' AND database=(SELECT oid FROM pg_database WHERE datname=current_database()))
 AND (a.state NOT IN ('claimed','running') OR a.id IS NULL OR (a.epoch=h.epoch AND a.boot=h.boot))
$$;
