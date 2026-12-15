-- Recovery without possession of an old token may degrade confidence, never assert success.
CREATE TABLE lifecycle.quarantine (
    channel uuid PRIMARY KEY REFERENCES public.channels,
    generation bigint NOT NULL,
    reason text NOT NULL CHECK (reason IN ('identity','backend','unconfirmed','boot')),
    since timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE lifecycle.confirmed (
    channel uuid PRIMARY KEY REFERENCES public.channels,
    generation bigint NOT NULL, state text NOT NULL, health text NOT NULL,
    confirmed_at timestamptz NOT NULL
);
INSERT INTO lifecycle.confirmed
SELECT channel,generation,observed_state,process_health,observed_at
FROM lifecycle.channel_observations WHERE process_health <> 'unknown';

CREATE FUNCTION lifecycle.record_quarantine(ch uuid, gen bigint, cause text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
    h lifecycle.host := lifecycle.worker_session();
    runtime_id uuid;
BEGIN
    SELECT o.id INTO STRICT runtime_id FROM lifecycle.operations o
      JOIN lifecycle.port_reservations p ON p.channel=o.channel AND p.runtime_generation=o.generation
      WHERE o.channel=ch AND o.generation=gen;
    INSERT INTO lifecycle.quarantine(channel,generation,reason) VALUES(ch,gen,cause)
      ON CONFLICT(channel) DO NOTHING;
    IF FOUND THEN
        INSERT INTO lifecycle.events(operation,event) VALUES(runtime_id,'quarantine_'||cause);
    END IF;
    INSERT INTO lifecycle.channel_observations
    VALUES(ch,gen,CASE WHEN cause='unconfirmed' THEN 'unknown' ELSE 'orphaned' END,'unknown','unknown',NULL,NULL,clock_timestamp(),h.epoch)
    ON CONFLICT(channel) DO UPDATE SET generation=gen,observed_state=excluded.observed_state,
        process_health='unknown',signal_state='unknown',applied_revision=NULL,exit_status=NULL,
        observed_at=excluded.observed_at,observation_epoch=h.epoch;
END $$;
GRANT CREATE ON SCHEMA lifecycle TO kl_worker;
ALTER FUNCTION lifecycle.record_quarantine OWNER TO kl_worker;
REVOKE CREATE ON SCHEMA lifecycle FROM kl_worker;
REVOKE EXECUTE ON FUNCTION lifecycle.record_quarantine FROM PUBLIC;
GRANT EXECUTE ON FUNCTION lifecycle.record_quarantine TO kl_supervisor;
GRANT SELECT,INSERT ON lifecycle.quarantine TO kl_worker;

CREATE FUNCTION lifecycle.guard_quarantine() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE gen bigint;
BEGIN
    SELECT generation INTO gen FROM lifecycle.quarantine WHERE channel=NEW.channel;
    IF NOT FOUND THEN RETURN NEW; END IF;
    IF NEW.action IN ('stop','disable') THEN
        IF NEW.state='succeeded' AND NEW.target_generation=gen
           AND NOT EXISTS (SELECT FROM lifecycle.port_reservations
                           WHERE channel=NEW.channel AND runtime_generation IS NOT NULL)
           AND EXISTS (SELECT FROM lifecycle.channel_observations
                       WHERE channel=NEW.channel AND generation=NEW.generation
                       AND observed_state='stopped' AND process_health='inactive') THEN
            DELETE FROM lifecycle.quarantine WHERE channel=NEW.channel;
            INSERT INTO lifecycle.events(operation,event) VALUES(NEW.id,'quarantine_resolved');
        END IF;
    ELSIF NEW.state NOT IN ('failed','superseded') THEN
        RAISE EXCEPTION 'quarantined';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER quarantine_guard BEFORE INSERT OR UPDATE ON lifecycle.operations
FOR EACH ROW EXECUTE FUNCTION lifecycle.guard_quarantine();

CREATE FUNCTION lifecycle.track_observation() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
    -- 003 Stop upserts retain the previous epoch on conflict. Stamp the verified completion.
    IF NEW.process_health='inactive' AND NEW.observed_state='stopped' THEN
        SELECT epoch INTO STRICT NEW.observation_epoch FROM lifecycle.host WHERE singleton;
    END IF;
    IF TG_OP='UPDATE' AND (NEW.generation<OLD.generation OR NEW.observed_at<OLD.observed_at
        OR (NEW.generation=OLD.generation AND OLD.process_health='exited'
            AND NEW.process_health IN ('healthy','degraded')))
    THEN RAISE EXCEPTION 'stale observation'; END IF;
    IF NEW.process_health<>'unknown' THEN
        IF NEW.process_health<>'inactive' AND EXISTS
            (SELECT FROM lifecycle.quarantine WHERE channel=NEW.channel)
        THEN RAISE EXCEPTION 'quarantined'; END IF;
        INSERT INTO lifecycle.confirmed VALUES(NEW.channel,NEW.generation,NEW.observed_state,NEW.process_health,NEW.observed_at)
        ON CONFLICT(channel) DO UPDATE SET generation=NEW.generation,state=NEW.observed_state,
            health=NEW.process_health,confirmed_at=NEW.observed_at;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER observation_update BEFORE UPDATE ON lifecycle.channel_observations
FOR EACH ROW EXECUTE FUNCTION lifecycle.track_observation();
CREATE TRIGGER observation_history AFTER INSERT ON lifecycle.channel_observations
FOR EACH ROW EXECUTE FUNCTION lifecycle.track_observation();
REVOKE EXECUTE ON FUNCTION lifecycle.guard_quarantine,lifecycle.track_observation FROM PUBLIC;

CREATE VIEW lifecycle.runtime AS
SELECT s.*,r.revision AS runtime_revision,r.boot AS runtime_boot,
       q.reason AS quarantine_reason,q.since AS quarantine_since,q.generation AS quarantine_generation,
       c.state AS last_confirmed_state,c.health AS last_confirmed_health,c.confirmed_at,
       c.generation AS confirmed_generation,
       extract(epoch FROM statement_timestamp()-o.observed_at) AS age_seconds,
       (o.observation_epoch=h.epoch AND s.boot=h.boot AND
         o.observed_at BETWEEN statement_timestamp()-interval '15 seconds' AND statement_timestamp()
         AND o.generation=coalesce(s.runtime_generation,s.generation)) AS fresh
FROM lifecycle.status s LEFT JOIN lifecycle.operations r ON r.id=s.runtime_op
LEFT JOIN lifecycle.quarantine q ON q.channel=s.channel
LEFT JOIN lifecycle.confirmed c ON c.channel=s.channel
LEFT JOIN lifecycle.channel_observations o ON o.channel=s.channel
LEFT JOIN lifecycle.host h ON h.singleton;
GRANT SELECT ON lifecycle.runtime TO kl_api,kl_supervisor;
