-- DBA provisions kl_authority before upgrade. Its only writes are via these routines.
GRANT USAGE ON SCHEMA lifecycle TO kl_authority;
CREATE TABLE lifecycle.exit_proofs (
 nonce uuid PRIMARY KEY, operation uuid NOT NULL REFERENCES lifecycle.operations,
 runtime_op uuid NOT NULL REFERENCES lifecycle.operations, generation bigint NOT NULL,
 boot uuid NOT NULL, prior_boot uuid NOT NULL, epoch uuid NOT NULL, fence bigint NOT NULL,
 slot integer NOT NULL, invocation uuid NOT NULL, service text NOT NULL,
 observed timestamptz NOT NULL DEFAULT clock_timestamp(), consumed timestamptz
);
CREATE UNIQUE INDEX one_consumption ON lifecycle.exit_proofs(operation) WHERE consumed IS NOT NULL;

-- Only the independent observer sees this restricted projection. Never return secrets.
CREATE FUNCTION lifecycle.authority_state(ch uuid) RETURNS jsonb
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

CREATE FUNCTION lifecycle.certify_exit(snapshot jsonb, invocation_id uuid, nonce_id uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE ch uuid := (snapshot->>'channel')::uuid;
BEGIN
 PERFORM pg_advisory_xact_lock(1263292240,2);
 IF snapshot IS NULL OR lifecycle.authority_state(ch) IS DISTINCT FROM snapshot
    OR snapshot->>'state'<>'claimed' OR snapshot->>'action' NOT IN ('stop','disable','restart','recover')
    OR snapshot->>'target' IS DISTINCT FROM snapshot->>'runtime'
    OR invocation_id='00000000-0000-0000-0000-000000000000'
    OR (snapshot->>'prior_boot'<>snapshot->>'boot' AND snapshot->>'action'<>'stop')
 THEN RAISE EXCEPTION 'stale evidence'; END IF;
 INSERT INTO lifecycle.exit_proofs(nonce,operation,runtime_op,generation,boot,prior_boot,epoch,fence,slot,invocation,service)
 VALUES(nonce_id,(snapshot->>'operation')::uuid,(snapshot->>'origin')::uuid,
   (snapshot->>'runtime')::bigint,(snapshot->>'boot')::uuid,(snapshot->>'prior_boot')::uuid,
   (snapshot->>'epoch')::uuid,(snapshot->>'fence')::bigint,(snapshot->>'slot')::integer,
   invocation_id,'kliper-gw@'||lpad(snapshot->>'slot',2,'0')||'.service');
END $$;

-- Cover release_runtime through finish_operation AND prepare_launch.
CREATE FUNCTION lifecycle.guard_release() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE used uuid;
BEGIN
 IF OLD.runtime_generation IS NOT NULL AND
   (TG_OP='DELETE' OR NEW.runtime_generation IS DISTINCT FROM OLD.runtime_generation) THEN
   UPDATE lifecycle.exit_proofs p SET consumed=clock_timestamp()
   FROM lifecycle.operations a,lifecycle.channel_intent i,lifecycle.host h
   WHERE i.channel=OLD.channel AND i.current_op=a.id AND a.channel=i.channel
     AND a.state='claimed' AND a.generation=i.generation AND a.target_generation=OLD.runtime_generation
     AND p.operation=a.id AND p.generation=a.target_generation AND p.fence=a.token
     AND p.epoch=a.epoch AND p.epoch=h.epoch AND p.boot=h.boot AND p.boot=a.boot
     AND p.consumed IS NULL AND p.observed BETWEEN clock_timestamp()-interval '2 seconds' AND clock_timestamp()
     AND p.nonce=(SELECT nonce FROM lifecycle.exit_proofs WHERE operation=a.id AND consumed IS NULL ORDER BY observed DESC LIMIT 1)
   RETURNING p.nonce INTO used;
   IF NOT FOUND THEN RAISE EXCEPTION 'independent exit proof required'; END IF;
   INSERT INTO lifecycle.events(operation,event)
     SELECT operation,CASE WHEN prior_boot<>boot THEN 'previous_boot_reconciled' ELSE 'exit_certified' END
     FROM lifecycle.exit_proofs WHERE nonce=used;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER proof_before_release BEFORE DELETE OR UPDATE ON lifecycle.port_reservations
FOR EACH ROW EXECUTE FUNCTION lifecycle.guard_release();

CREATE FUNCTION lifecycle.confirm_empty(snapshot jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE ch uuid := (snapshot->>'channel')::uuid;
BEGIN
 PERFORM pg_advisory_xact_lock(1263292240,2);
 IF snapshot IS NULL OR lifecycle.authority_state(ch) IS DISTINCT FROM snapshot
   OR snapshot->>'desired'<>'stopped' OR snapshot->>'runtime' IS NOT NULL
   OR snapshot->>'quarantine' IS NOT NULL OR EXISTS (SELECT FROM lifecycle.queue WHERE channel=ch AND action NOT IN ('stop','disable'))
 THEN RAISE EXCEPTION 'slot not stopped'; END IF;
 INSERT INTO lifecycle.channel_observations VALUES(ch,(snapshot->>'generation')::bigint,
 'stopped','inactive','absent',NULL,NULL,clock_timestamp(),(snapshot->>'epoch')::uuid)
 ON CONFLICT(channel) DO UPDATE SET generation=excluded.generation,observed_state='stopped',
 process_health='inactive',signal_state='absent',applied_revision=NULL,observed_at=clock_timestamp();
END $$;
REVOKE EXECUTE ON FUNCTION lifecycle.guard_release,lifecycle.authority_state,lifecycle.certify_exit,lifecycle.confirm_empty FROM PUBLIC;
GRANT EXECUTE ON FUNCTION lifecycle.authority_state,lifecycle.certify_exit,lifecycle.confirm_empty TO kl_authority;

-- Mark the data source per worker epoch, without exposing session IDs to the API.
CREATE TABLE lifecycle.observer_session (
 singleton boolean PRIMARY KEY CHECK(singleton), epoch uuid NOT NULL,
 seen_at timestamptz NOT NULL);
CREATE FUNCTION lifecycle.authority_pulse(ch uuid, expected_epoch uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE s jsonb:=lifecycle.authority_state(ch);
BEGIN
 IF s IS NULL OR s->>'slot'<>'1' OR (s->>'epoch')::uuid IS DISTINCT FROM expected_epoch
 THEN RAISE EXCEPTION 'observer epoch mismatch'; END IF;
 INSERT INTO lifecycle.observer_session VALUES(true,expected_epoch,clock_timestamp())
 ON CONFLICT(singleton) DO UPDATE SET epoch=excluded.epoch, seen_at=excluded.seen_at;
END $$;
REVOKE EXECUTE ON FUNCTION lifecycle.authority_pulse FROM PUBLIC;
GRANT EXECUTE ON FUNCTION lifecycle.authority_pulse TO kl_authority;

CREATE OR REPLACE VIEW lifecycle.runtime AS
SELECT s.channel,s.desired_state,s.generation,s.boot,s.current_op,s.disable_pending,
       s.slot,s.config_revision,s.runtime_generation,s.runtime_op,s.runtime_state,
       s.observed_generation,s.observed_state,s.process_health,s.signal_state,s.applied_revision,
       s.observed_at,s.exit_status,r.revision AS runtime_revision,r.boot AS runtime_boot,
       q.reason AS quarantine_reason,q.since AS quarantine_since,q.generation AS quarantine_generation,
       c.state AS last_confirmed_state,c.health AS last_confirmed_health,c.confirmed_at,
       c.generation AS confirmed_generation,
       extract(epoch FROM statement_timestamp()-o.observed_at) AS age_seconds,
       (o.observation_epoch=h.epoch AND (s.boot=h.boot OR (s.desired_state='stopped' AND s.runtime_generation IS NULL AND o.observed_state='stopped')) AND
         o.observed_at BETWEEN statement_timestamp()-interval '15 seconds' AND statement_timestamp()
         AND o.generation=coalesce(s.runtime_generation,s.generation)
         AND (os.epoch IS NULL OR (os.seen_at BETWEEN statement_timestamp()-interval '15 seconds' AND statement_timestamp()
              AND EXISTS(SELECT FROM pg_catalog.pg_locks WHERE pid=h.backend AND locktype='advisory'
                  AND classid=1263292240 AND objid=3 AND objsubid=2 AND granted AND mode='ExclusiveLock')))) AS fresh,
       os.epoch IS NOT NULL AS systemd_observer
FROM lifecycle.status s LEFT JOIN lifecycle.operations r ON r.id=s.runtime_op
LEFT JOIN lifecycle.quarantine q ON q.channel=s.channel
LEFT JOIN lifecycle.confirmed c ON c.channel=s.channel
LEFT JOIN lifecycle.channel_observations o ON o.channel=s.channel
LEFT JOIN lifecycle.host h ON h.singleton
LEFT JOIN lifecycle.observer_session os ON s.slot=1 AND os.epoch=h.epoch;
