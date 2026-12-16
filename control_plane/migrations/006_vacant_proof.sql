-- Independent proof that a slot is empty, for a Start that never produced a recorded invocation.
-- 001-005 stay immutable. A vacant proof is bound to the same operation, generation, fence,
-- epoch and boot as an exit proof, and is consumed once by the same release trigger.
ALTER TABLE lifecycle.exit_proofs ALTER COLUMN invocation DROP NOT NULL;
ALTER TABLE lifecycle.exit_proofs ADD COLUMN basis text NOT NULL DEFAULT 'invocation'
 CHECK (basis IN ('invocation','vacant'));
ALTER TABLE lifecycle.exit_proofs ADD CONSTRAINT proof_basis_matches
 CHECK (basis='vacant' OR invocation IS NOT NULL);

CREATE FUNCTION lifecycle.certify_vacant(snapshot jsonb, invocation_id uuid, nonce_id uuid)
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
 INSERT INTO lifecycle.exit_proofs(nonce,operation,runtime_op,generation,boot,prior_boot,epoch,fence,slot,invocation,service,basis)
 VALUES(nonce_id,(snapshot->>'operation')::uuid,(snapshot->>'origin')::uuid,
   (snapshot->>'runtime')::bigint,(snapshot->>'boot')::uuid,(snapshot->>'prior_boot')::uuid,
   (snapshot->>'epoch')::uuid,(snapshot->>'fence')::bigint,(snapshot->>'slot')::integer,
   invocation_id,'kliper-gw@'||lpad(snapshot->>'slot',2,'0')||'.service','vacant');
END $$;
REVOKE EXECUTE ON FUNCTION lifecycle.certify_vacant FROM PUBLIC;
GRANT EXECUTE ON FUNCTION lifecycle.certify_vacant TO kl_authority;

-- Same release rule as 005. Only the audit event differs for the basis of the proof.
CREATE OR REPLACE FUNCTION lifecycle.guard_release() RETURNS trigger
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
     SELECT operation,CASE WHEN basis='vacant' THEN 'vacant_exit_certified'
                           WHEN prior_boot<>boot THEN 'previous_boot_reconciled'
                           ELSE 'exit_certified' END
     FROM lifecycle.exit_proofs WHERE nonce=used;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $$;

-- Read-only view of one operation for the lab REST adapter. No secrets, no snapshots.
CREATE FUNCTION lifecycle.operation_status(op uuid)
RETURNS TABLE(id uuid, channel uuid, action text, state text, generation bigint,
              created_at timestamptz, events text[])
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT o.id,o.channel,o.action,o.state,o.generation,o.created_at,
        ARRAY(SELECT e.event FROM lifecycle.events e WHERE e.operation=o.id ORDER BY e.recorded_at)
 FROM lifecycle.operations o WHERE o.id=op
$$;
REVOKE EXECUTE ON FUNCTION lifecycle.operation_status FROM PUBLIC;
GRANT EXECUTE ON FUNCTION lifecycle.operation_status TO kl_api;
