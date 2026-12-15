-- All writers take the same transaction lock before port or channel changes.
CREATE SCHEMA lifecycle;
REVOKE ALL ON SCHEMA lifecycle FROM PUBLIC;
GRANT USAGE ON SCHEMA lifecycle TO kl_api, kl_supervisor, kl_auditor;
GRANT USAGE, CREATE ON SCHEMA lifecycle TO kl_config, kl_worker;

CREATE TABLE lifecycle.key_probe (singleton boolean PRIMARY KEY CHECK(singleton), probe bytea NOT NULL);
CREATE TABLE lifecycle.host (singleton boolean PRIMARY KEY CHECK(singleton), boot uuid NOT NULL,
    epoch uuid NOT NULL, backend integer NOT NULL);
CREATE TABLE lifecycle.channel_intent (
    channel uuid PRIMARY KEY REFERENCES public.channels,
    desired_state text NOT NULL DEFAULT 'stopped' CHECK(desired_state IN ('running','stopped')),
    generation bigint NOT NULL DEFAULT 0,
    boot uuid, current_op uuid, disable_pending boolean NOT NULL DEFAULT false
);
INSERT INTO lifecycle.channel_intent(channel) SELECT id FROM public.channels;
ALTER TABLE public.channels DROP COLUMN desired_state;

CREATE TABLE lifecycle.port_reservations (
    port integer PRIMARY KEY CHECK(port BETWEEN 1024 AND 65535),
    channel uuid NOT NULL REFERENCES public.channels,
    configured boolean NOT NULL, runtime_generation bigint,
    CHECK(configured OR runtime_generation IS NOT NULL)
);
CREATE UNIQUE INDEX one_runtime ON lifecycle.port_reservations(channel) WHERE runtime_generation IS NOT NULL;
INSERT INTO lifecycle.port_reservations SELECT bind_port,id,true,NULL FROM public.channels WHERE enabled;

CREATE TABLE lifecycle.snapshots (
    channel uuid REFERENCES public.channels, generation bigint, revision bigint NOT NULL,
    configuration jsonb NOT NULL, ciphertext bytea, PRIMARY KEY(channel,generation)
);
CREATE SEQUENCE lifecycle.fence;
CREATE TABLE lifecycle.operations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    channel uuid NOT NULL REFERENCES public.channels,
    action text NOT NULL CHECK(action IN ('start','restart','stop','disable','enable','recover')),
    generation bigint NOT NULL, target_generation bigint,
    boot uuid NOT NULL, revision bigint NOT NULL,
    actor text NOT NULL, request_id uuid NOT NULL, expected_revision bigint,
    UNIQUE(channel,actor,action,request_id), UNIQUE(channel,generation),
    state text NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','claimed','running','failed','succeeded','superseded')),
    token bigint, epoch uuid, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    due timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX operations_recovery ON lifecycle.operations(channel,created_at) WHERE action='recover';
CREATE TABLE lifecycle.channel_observations (
    channel uuid PRIMARY KEY REFERENCES public.channels, generation bigint NOT NULL,
    observed_state text NOT NULL, process_health text NOT NULL, signal_state text NOT NULL,
    applied_revision bigint, exit_status integer, observed_at timestamptz NOT NULL, observation_epoch uuid
);
CREATE TABLE lifecycle.events (
    operation uuid NOT NULL REFERENCES lifecycle.operations,
    event text NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE VIEW lifecycle.audit AS
    SELECT e.recorded_at,o.channel,o.id,o.action,o.actor,o.generation,o.revision,e.event
    FROM lifecycle.events e JOIN lifecycle.operations o ON e.operation=o.id;
CREATE VIEW lifecycle.config_history AS
    SELECT channel_id,revision,actor,changed_at,passphrase_action FROM public.channel_audit;
CREATE VIEW lifecycle.channels AS
    SELECT c.id,c.slot,c.configuration,c.revision,i.desired_state,
           c.passphrase_ciphertext IS NOT NULL AS has_passphrase
    FROM public.channels c JOIN lifecycle.channel_intent i ON c.id=i.channel;
CREATE VIEW lifecycle.queue AS
    SELECT o.id,o.channel,c.slot,o.action,o.generation,o.target_generation,o.revision,o.state,o.due,o.boot
    FROM lifecycle.operations o JOIN public.channels c ON c.id=o.channel
    WHERE o.state IN ('queued','claimed','running');
CREATE VIEW lifecycle.status AS
    SELECT i.*, c.slot, c.revision AS config_revision,p.runtime_generation,r.id AS runtime_op,
           r.state AS runtime_state, o.generation AS observed_generation,
           o.observed_state,o.process_health,o.signal_state,o.applied_revision,o.observed_at,o.exit_status
    FROM lifecycle.channel_intent i JOIN public.channels c ON c.id=i.channel
    LEFT JOIN lifecycle.channel_observations o ON o.channel=i.channel
    LEFT JOIN lifecycle.port_reservations p ON p.channel=i.channel AND p.runtime_generation IS NOT NULL
    LEFT JOIN lifecycle.operations r ON r.channel=i.channel AND r.generation=p.runtime_generation;

-- Configuration writes and the synchronous enabled transition on inactive slots.
CREATE FUNCTION lifecycle.save_config(ch uuid, n integer, expected bigint, cfg jsonb,
    changed boolean, secret bytea, who text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
    p integer := (cfg->>'bind_port')::integer;
    active boolean := (cfg->>'enabled')::boolean;
    rev bigint;
BEGIN
    PERFORM pg_advisory_xact_lock(1263292240,2);
    IF p IS NULL OR p NOT BETWEEN 1024 AND 65535 OR active IS NULL OR ch IS NULL
       OR n IS NULL OR n NOT BETWEEN 1 AND 10 OR who IS NULL
       OR cfg ?| ARRAY['passphrase','passphrase_ciphertext','desired_state'] OR changed IS NULL THEN
        RAISE EXCEPTION 'invalid config';
    END IF;
    IF expected IS NULL THEN
        INSERT INTO public.channels(id,slot,configuration,bind_port,enabled,passphrase_ciphertext)
        VALUES(ch,n,cfg,p,active,secret) RETURNING revision INTO rev;
        INSERT INTO lifecycle.channel_intent(channel) VALUES(ch);
    ELSE
        IF EXISTS (SELECT FROM lifecycle.channel_intent WHERE channel=ch AND
            (disable_pending OR (NOT active AND (desired_state='running' OR EXISTS
              (SELECT FROM lifecycle.port_reservations WHERE channel=ch AND runtime_generation IS NOT NULL))))) THEN
            RAISE EXCEPTION 'lifecycle conflict' USING ERRCODE='K0001';
        END IF;
        UPDATE public.channels SET configuration=cfg, bind_port=p, enabled=active, revision=revision+1,
            passphrase_ciphertext=CASE WHEN changed THEN secret ELSE passphrase_ciphertext END
        WHERE id=ch AND revision=expected RETURNING revision INTO rev;
        IF NOT FOUND THEN RAISE EXCEPTION 'revision mismatch' USING ERRCODE='K0002'; END IF;
    END IF;
    DELETE FROM lifecycle.port_reservations WHERE channel=ch AND runtime_generation IS NULL;
    UPDATE lifecycle.port_reservations SET configured=false WHERE channel=ch;
    IF active THEN
        INSERT INTO lifecycle.port_reservations AS r VALUES(p,ch,true,NULL)
        ON CONFLICT(port) DO UPDATE SET configured=true WHERE r.channel=ch;
        IF NOT FOUND THEN RAISE EXCEPTION 'reserved' USING ERRCODE='K0001'; END IF;
    END IF;
    INSERT INTO public.channel_audit(channel_id,revision,actor,configuration,passphrase_action)
    VALUES(ch,rev,who,cfg,CASE WHEN NOT changed THEN 'unchanged' WHEN secret IS NULL THEN 'cleared' ELSE 'set' END);
EXCEPTION
    WHEN unique_violation THEN
        RAISE EXCEPTION 'reservation conflict' USING ERRCODE='K0001';
    WHEN integrity_constraint_violation THEN
        RAISE EXCEPTION 'configuration rejected' USING ERRCODE='K0003';
END $$;
ALTER FUNCTION lifecycle.save_config OWNER TO kl_config;

-- Called only by enqueue or the narrowly scoped finalization path.
CREATE FUNCTION lifecycle.set_enabled(ch uuid, flag boolean, who text) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
    IF NOT flag THEN
        DELETE FROM lifecycle.port_reservations WHERE channel=ch AND runtime_generation IS NULL;
    ELSE
        INSERT INTO lifecycle.port_reservations SELECT bind_port,id,true,NULL FROM public.channels WHERE id=ch;
    END IF;
    WITH updated AS (
        UPDATE public.channels SET enabled=flag, configuration=configuration || jsonb_build_object('enabled',flag),
            revision=revision+1 WHERE id=ch RETURNING id,revision,configuration
    )
    INSERT INTO public.channel_audit(channel_id,revision,actor,configuration,passphrase_action)
    SELECT id,revision,who,configuration,'unchanged' FROM updated;
END $$;

CREATE FUNCTION lifecycle.enqueue_operation(ch uuid, cmd text, who text, key_id uuid, expected bigint)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
    i lifecycle.channel_intent;
    c public.channels;
    prev lifecycle.operations;
    op uuid;
    b uuid;
    old_gen bigint;
    launch boolean := cmd IN ('start','restart');
BEGIN
    PERFORM pg_advisory_xact_lock(1263292240,2);
    SELECT * INTO prev FROM lifecycle.operations WHERE channel=ch AND action=cmd AND actor=who AND request_id=key_id;
    IF FOUND THEN
        IF prev.expected_revision IS DISTINCT FROM expected THEN RAISE EXCEPTION 'key conflict'; END IF;
        RETURN prev.id;
    END IF;
    SELECT boot INTO STRICT b FROM lifecycle.host;
    SELECT * INTO STRICT i FROM lifecycle.channel_intent WHERE channel=ch;
    SELECT * INTO STRICT c FROM public.channels WHERE id=ch;
    SELECT runtime_generation INTO old_gen FROM lifecycle.port_reservations WHERE channel=ch AND runtime_generation IS NOT NULL;
    IF cmd NOT IN ('start','restart','stop','enable','disable')
       OR (cmd <> 'stop' AND c.revision IS DISTINCT FROM expected)
       OR (i.disable_pending AND cmd NOT IN ('disable','stop'))
       OR (cmd IN ('start','enable') AND (old_gen IS NOT NULL OR i.desired_state='running'))
       OR (launch AND NOT c.enabled)
       OR (cmd='restart' AND (i.boot IS DISTINCT FROM b OR i.desired_state <> 'running'))
       OR (cmd IN ('start','restart','enable') AND EXISTS
           (SELECT FROM lifecycle.queue WHERE channel=ch)) THEN
        RAISE EXCEPTION 'invalid transition';
    END IF;
    WITH stale AS (
        UPDATE lifecycle.operations SET state='superseded'
        WHERE id=i.current_op AND state IN ('queued','claimed','running') RETURNING id
    ) INSERT INTO lifecycle.events SELECT id,'superseded' FROM stale;

    -- A rejected plan may restore an older current_op. Never reuse its sequence number.
    SELECT coalesce(max(generation),0)+1 INTO i.generation FROM lifecycle.operations WHERE channel=ch;
    IF cmd IN ('stop','disable') THEN
        UPDATE lifecycle.channel_observations SET observed_state='unknown',process_health='unknown',
            signal_state='unknown',observed_at=clock_timestamp() WHERE channel=ch;
    END IF;
    INSERT INTO lifecycle.operations(channel,action,generation,target_generation,boot,revision,actor,request_id,expected_revision)
    VALUES(ch,cmd,i.generation,old_gen,b,c.revision,who,key_id,expected) RETURNING id INTO op;
    INSERT INTO lifecycle.events(operation,event) VALUES(op,'queued');
    IF launch THEN
        INSERT INTO lifecycle.snapshots VALUES(ch,i.generation,c.revision,c.configuration,c.passphrase_ciphertext);
    ELSIF cmd='enable' THEN
        IF NOT c.enabled THEN PERFORM lifecycle.set_enabled(ch,true,who); END IF;
        UPDATE lifecycle.operations SET state='succeeded' WHERE id=op;
        INSERT INTO lifecycle.events(operation,event) VALUES(op,'succeeded');
    END IF;
    UPDATE lifecycle.channel_intent SET current_op=op,generation=i.generation,boot=b,
        desired_state=CASE WHEN launch THEN 'running' ELSE 'stopped' END,
        disable_pending=i.disable_pending OR cmd='disable' WHERE channel=ch;
    RETURN op;
END $$;
ALTER FUNCTION lifecycle.enqueue_operation OWNER TO kl_config;

-- One dedicated PostgreSQL session per supervisor. A reconnect fences all old claims.
CREATE FUNCTION lifecycle.register_worker(host_boot uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
    instance uuid := gen_random_uuid();
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN RAISE EXCEPTION 'require read committed'; END IF;
    IF NOT pg_try_advisory_lock(1263292240,3) THEN RAISE EXCEPTION 'worker busy'; END IF;
    PERFORM pg_advisory_xact_lock(1263292240,2);
    INSERT INTO lifecycle.host VALUES(true,host_boot,instance,pg_backend_pid())
    ON CONFLICT(singleton) DO UPDATE SET boot=host_boot,epoch=instance,backend=pg_backend_pid();
    WITH stale AS (
        UPDATE lifecycle.operations SET state='superseded'
        WHERE boot<>host_boot AND state IN ('queued','claimed','running') RETURNING id
    ) INSERT INTO lifecycle.events SELECT id,'host_reboot' FROM stale;
    -- No lease release by inference. Reconcile old leases via explicit Stop.
    INSERT INTO lifecycle.events(operation,event)
        SELECT current_op,'boot_fenced' FROM lifecycle.channel_intent WHERE boot<>host_boot AND current_op IS NOT NULL;
    UPDATE lifecycle.channel_intent SET desired_state='stopped',current_op=NULL
    WHERE boot<>host_boot;
    RETURN instance;
END $$;

CREATE FUNCTION lifecycle.worker_session() RETURNS lifecycle.host
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE h lifecycle.host;
BEGIN
    PERFORM pg_advisory_xact_lock(1263292240,2);
    IF current_setting('transaction_isolation') <> 'read committed' THEN RAISE EXCEPTION 'require read committed'; END IF;
    SELECT * INTO STRICT h FROM lifecycle.host WHERE backend=pg_backend_pid()
      AND EXISTS (SELECT FROM pg_locks WHERE pid=pg_backend_pid() AND locktype='advisory'
                  AND classid=1263292240 AND objid=3 AND objsubid=2 AND granted AND mode='ExclusiveLock');
    RETURN h;
END $$;

CREATE FUNCTION lifecycle.claim_operation(op uuid) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
    h lifecycle.host := lifecycle.worker_session();
    fence bigint;
BEGIN
    UPDATE lifecycle.operations o SET state='claimed',token=nextval('lifecycle.fence'),epoch=h.epoch
    FROM lifecycle.channel_intent i WHERE o.id=op AND i.current_op=o.id AND o.boot=h.boot
      AND o.generation=i.generation AND o.due<=clock_timestamp()
      AND (o.state='queued' OR (o.state IN ('claimed','running') AND o.epoch<>h.epoch))
    RETURNING o.token INTO STRICT fence;
    INSERT INTO lifecycle.events(operation,event) VALUES(op,'claimed');
    RETURN fence;
END $$;

CREATE FUNCTION lifecycle.checked(op uuid, fence bigint) RETURNS lifecycle.operations
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE
    h lifecycle.host := lifecycle.worker_session();
    job lifecycle.operations;
BEGIN
    SELECT o.* INTO STRICT job FROM lifecycle.operations o JOIN lifecycle.channel_intent i
      ON i.current_op=o.id AND i.generation=o.generation
    WHERE o.id=op AND o.token=fence AND o.boot=h.boot AND o.epoch=h.epoch
      AND o.state IN ('claimed','running');
    RETURN job;
END $$;

CREATE FUNCTION lifecycle.read_launch_config(op uuid, fence bigint)
RETURNS TABLE(config jsonb, secret bytea, revision bigint)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE job lifecycle.operations := lifecycle.checked(op,fence);
BEGIN
    RETURN QUERY SELECT s.configuration,s.ciphertext,s.revision FROM lifecycle.snapshots s
      WHERE s.channel=job.channel AND s.generation=job.generation AND s.revision=job.revision;
END $$;

CREATE FUNCTION lifecycle.release_runtime(ch uuid, target bigint) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
    IF EXISTS (SELECT FROM lifecycle.port_reservations WHERE channel=ch AND runtime_generation IS NOT NULL
               AND runtime_generation IS DISTINCT FROM target) THEN RAISE EXCEPTION 'lease mismatch'; END IF;
    DELETE FROM lifecycle.port_reservations WHERE channel=ch AND NOT configured AND runtime_generation=target;
    UPDATE lifecycle.port_reservations SET runtime_generation=NULL WHERE channel=ch AND runtime_generation=target;
END $$;

-- Called after policy validation and confirmation of previous generation exit.
CREATE FUNCTION lifecycle.prepare_launch(op uuid, fence bigint, exited_generation bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
    job lifecycle.operations := lifecycle.checked(op,fence);
    p integer;
BEGIN
    IF job.state<>'claimed' OR job.action NOT IN ('start','restart','recover')
       OR exited_generation IS DISTINCT FROM job.target_generation THEN RAISE EXCEPTION 'invalid launch'; END IF;
    SELECT (s.configuration->>'bind_port')::integer INTO STRICT p FROM lifecycle.snapshots s
      JOIN public.channels c ON c.id=s.channel
      WHERE s.channel=job.channel AND s.generation=job.generation AND c.enabled
      AND (job.action='recover' OR c.revision=s.revision OR EXISTS (
          SELECT FROM lifecycle.port_reservations WHERE channel=job.channel AND runtime_generation=job.generation));
    IF NOT EXISTS (SELECT FROM lifecycle.port_reservations WHERE channel=job.channel AND runtime_generation=job.generation) THEN
        PERFORM lifecycle.release_runtime(job.channel,exited_generation);
        INSERT INTO lifecycle.port_reservations AS r VALUES(p,job.channel,false,job.generation)
        ON CONFLICT(port) DO UPDATE SET runtime_generation=job.generation WHERE r.channel=job.channel;
        IF NOT FOUND THEN RAISE EXCEPTION 'lease conflict'; END IF;
    END IF;
    UPDATE lifecycle.operations SET state='running' WHERE id=op;
    INSERT INTO lifecycle.events(operation,event) VALUES(op,'launch_pending');
END $$;

CREATE FUNCTION lifecycle.record_observation(op uuid, fence bigint, observed text, health text,
    signal text, exit_code integer DEFAULT NULL) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
    h lifecycle.host := lifecycle.worker_session();
    job lifecycle.operations;
BEGIN
    SELECT o.* INTO STRICT job FROM lifecycle.operations o JOIN lifecycle.channel_intent i ON i.channel=o.channel
      JOIN lifecycle.port_reservations p ON p.channel=o.channel AND p.runtime_generation IS NOT NULL
      WHERE o.id=op AND o.boot=h.boot AND o.epoch=h.epoch AND o.token=fence AND (
        (i.desired_state='running' AND p.runtime_generation=o.generation AND o.state IN ('running','succeeded'))
        OR (i.current_op=o.id AND o.action IN ('stop','disable','restart') AND o.target_generation=p.runtime_generation
            AND o.state IN ('claimed','failed') AND observed IN ('unknown','orphaned') AND health='unknown'));
    IF job.action IN ('stop','disable') OR (job.action='restart' AND job.state IN ('claimed','failed')) THEN
        job.generation := job.target_generation;
        job.revision := NULL;
        signal := 'unknown';
    END IF;
    IF observed NOT IN ('listening','connecting','streaming','reconnecting','unknown','failed','orphaned')
       OR health NOT IN ('healthy','degraded','unknown','exited')
       OR signal NOT IN ('present','absent','unknown')
       OR (health='exited' AND observed<>'failed') THEN RAISE EXCEPTION 'invalid observation'; END IF;
    INSERT INTO lifecycle.channel_observations VALUES(job.channel,job.generation,observed,health,signal,
        CASE WHEN health='exited' THEN NULL ELSE job.revision END,exit_code,clock_timestamp(),h.epoch)
    ON CONFLICT(channel) DO UPDATE SET generation=excluded.generation,observed_state=observed,
        process_health=health,signal_state=signal,applied_revision=excluded.applied_revision,
        exit_status=exit_code,observed_at=excluded.observed_at,observation_epoch=h.epoch;
END $$;

CREATE FUNCTION lifecycle.finish_operation(op uuid, fence bigint, success boolean, inactive boolean)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
    job lifecycle.operations := lifecycle.checked(op,fence);
    outcome text := CASE WHEN success THEN 'succeeded' ELSE 'failed' END;
BEGIN
    IF success AND job.action IN ('disable','stop') THEN
        IF inactive IS NOT TRUE THEN RAISE EXCEPTION 'unconfirmed exit'; END IF;
        PERFORM lifecycle.release_runtime(job.channel,job.target_generation);
        IF job.action='disable' THEN
            UPDATE lifecycle.channel_intent SET disable_pending=false
            WHERE channel=job.channel AND disable_pending AND desired_state='stopped' AND current_op=op;
            IF NOT FOUND THEN RAISE EXCEPTION 'disable not authorized'; END IF;
            IF EXISTS (SELECT FROM public.channels WHERE id=job.channel AND enabled) THEN
                PERFORM lifecycle.set_enabled(job.channel,false,job.actor);
            END IF;
        END IF;
        INSERT INTO lifecycle.channel_observations VALUES(job.channel,job.generation,'stopped','inactive','absent',NULL,NULL,clock_timestamp(),job.epoch)
        ON CONFLICT(channel) DO UPDATE SET generation=job.generation,observed_state='stopped',
          process_health='inactive',signal_state='absent',applied_revision=NULL,exit_status=NULL,observed_at=clock_timestamp();
    ELSIF success THEN
        IF job.state<>'running' OR inactive IS DISTINCT FROM false OR NOT EXISTS (
            SELECT FROM lifecycle.channel_observations WHERE channel=job.channel AND generation=job.generation
            AND observation_epoch=job.epoch AND observed_state IN ('listening','streaming','connecting') AND process_health IN ('healthy','degraded')
        ) THEN RAISE EXCEPTION 'no launch confirmation'; END IF;
    END IF;
    IF success IS FALSE AND inactive IS FALSE AND job.action='restart' AND job.state='claimed' THEN
        -- Rejection before teardown preserves the authorized owner of the live lease.
        UPDATE lifecycle.channel_intent i SET current_op=o.id,generation=o.generation
        FROM lifecycle.operations o JOIN lifecycle.port_reservations p
          ON p.channel=o.channel AND p.runtime_generation=o.generation
        WHERE i.channel=job.channel AND o.channel=i.channel AND o.generation=job.target_generation
          AND o.state='succeeded' AND o.boot=job.boot;
    END IF;
    UPDATE lifecycle.operations SET state=outcome WHERE id=op;
    INSERT INTO lifecycle.events(operation,event) VALUES(op,outcome);
END $$;

CREATE FUNCTION lifecycle.begin_recovery(ch uuid, prior bigint, host_boot uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
    h lifecycle.host := lifecycle.worker_session();
    src lifecycle.operations;
    attempts integer;
    next_gen bigint;
    op uuid;
BEGIN
    SELECT o.* INTO STRICT src FROM lifecycle.channel_intent i JOIN lifecycle.operations o ON o.id=i.current_op
      JOIN lifecycle.channel_observations v ON v.channel=i.channel AND v.generation=i.generation
      JOIN lifecycle.port_reservations p ON p.channel=i.channel AND p.runtime_generation=i.generation
      WHERE i.channel=ch AND i.desired_state='running' AND NOT i.disable_pending
        AND i.generation=prior AND i.boot=host_boot AND i.boot=h.boot AND o.boot=h.boot
        AND o.state='succeeded' AND o.action IN ('start','restart','recover')
        AND v.observed_state='failed' AND v.process_health='exited';
    SELECT count(*) INTO attempts FROM lifecycle.operations WHERE channel=ch AND action='recover'
        AND created_at>clock_timestamp()-interval '5 minutes';
    -- A burst that consumed the budget stays fenced until explicit authorization.
    IF src.action='recover' AND (SELECT count(*) FROM lifecycle.operations
        WHERE channel=ch AND action='recover' AND created_at BETWEEN src.created_at-interval '5 minutes' AND src.created_at)>=3
    THEN RAISE EXCEPTION 'budget exhausted'; END IF;
    IF attempts>=3 THEN RAISE EXCEPTION 'budget exhausted'; END IF;
    SELECT max(generation)+1 INTO next_gen FROM lifecycle.operations WHERE channel=ch;
    INSERT INTO lifecycle.snapshots SELECT ch,next_gen,revision,configuration,ciphertext
        FROM lifecycle.snapshots WHERE channel=ch AND generation=prior AND revision=src.revision;
    IF NOT FOUND THEN RAISE EXCEPTION 'missing snapshot'; END IF;
    INSERT INTO lifecycle.operations(channel,action,generation,target_generation,boot,revision,actor,request_id,due)
        VALUES(ch,'recover',next_gen,prior,h.boot,src.revision,'recovery',gen_random_uuid(),
               clock_timestamp()+make_interval(secs=>power(2,attempts))) RETURNING id INTO op;
    UPDATE lifecycle.channel_intent SET current_op=op,generation=next_gen WHERE channel=ch;
    INSERT INTO lifecycle.events(operation,event) VALUES(op,'queued');
    RETURN op;
END $$;

-- Rebind observation authority after same-boot reconciliation. No new launch.
CREATE FUNCTION lifecycle.adopt_operation(op uuid, gen bigint) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
    h lifecycle.host := lifecycle.worker_session();
    fence bigint;
BEGIN
    UPDATE lifecycle.operations o SET token=nextval('lifecycle.fence'),epoch=h.epoch
      FROM lifecycle.channel_intent i JOIN lifecycle.port_reservations p ON p.channel=i.channel
      WHERE o.id=op AND o.channel=i.channel AND p.runtime_generation=o.generation AND i.desired_state='running'
        AND o.boot=h.boot AND o.state='succeeded' AND o.generation=gen AND o.epoch<>h.epoch
    RETURNING o.token INTO STRICT fence;
    INSERT INTO lifecycle.events(operation,event) VALUES(op,'adopted');
    RETURN fence;
END $$;

-- Revalidate immediately before a process action, outside any longer transaction.
CREATE FUNCTION lifecycle.check_action(op uuid, fence bigint) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE job lifecycle.operations := lifecycle.checked(op,fence);
BEGIN
    RETURN job.action NOT IN ('start','restart') OR EXISTS (
        SELECT FROM public.channels c WHERE c.id=job.channel AND c.revision=job.revision
    ) OR EXISTS (
        SELECT FROM lifecycle.port_reservations p
        WHERE p.channel=job.channel AND p.runtime_generation=job.generation
    );
END $$;
ALTER FUNCTION lifecycle.check_action OWNER TO kl_worker;
ALTER FUNCTION lifecycle.register_worker OWNER TO kl_worker;
ALTER FUNCTION lifecycle.claim_operation OWNER TO kl_worker;
ALTER FUNCTION lifecycle.read_launch_config OWNER TO kl_worker;
ALTER FUNCTION lifecycle.prepare_launch OWNER TO kl_worker;
ALTER FUNCTION lifecycle.record_observation OWNER TO kl_worker;
ALTER FUNCTION lifecycle.finish_operation OWNER TO kl_worker;
ALTER FUNCTION lifecycle.begin_recovery OWNER TO kl_worker;
ALTER FUNCTION lifecycle.adopt_operation OWNER TO kl_worker;
REVOKE CREATE ON SCHEMA lifecycle FROM kl_config,kl_worker;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lifecycle FROM PUBLIC;
REVOKE ALL ON public.channels,public.channel_audit,public.schema_migrations FROM PUBLIC,kl_api,kl_supervisor,kl_auditor;

GRANT SELECT ON public.schema_migrations,lifecycle.key_probe,lifecycle.channels,lifecycle.status TO kl_api;
GRANT SELECT ON lifecycle.audit,lifecycle.config_history TO kl_auditor;
GRANT SELECT ON lifecycle.queue,lifecycle.status TO kl_supervisor;
GRANT EXECUTE ON FUNCTION lifecycle.save_config,lifecycle.enqueue_operation TO kl_api;
GRANT EXECUTE ON FUNCTION lifecycle.check_action,lifecycle.register_worker,lifecycle.claim_operation,lifecycle.read_launch_config,
    lifecycle.prepare_launch,lifecycle.record_observation,lifecycle.finish_operation,lifecycle.begin_recovery,
    lifecycle.adopt_operation TO kl_supervisor;

GRANT SELECT ON public.channels,lifecycle.host,lifecycle.queue TO kl_config;
GRANT INSERT,UPDATE(configuration,revision,bind_port,enabled,passphrase_ciphertext) ON public.channels TO kl_config;
GRANT INSERT ON lifecycle.snapshots TO kl_config;
GRANT SELECT(channel),UPDATE(observed_state,process_health,signal_state,observed_at) ON lifecycle.channel_observations TO kl_config;
GRANT SELECT,INSERT,UPDATE ON lifecycle.channel_intent TO kl_config;
GRANT SELECT,INSERT,UPDATE(state) ON lifecycle.operations TO kl_config;
GRANT INSERT ON public.channel_audit,lifecycle.events TO kl_config,kl_worker;
GRANT SELECT,INSERT,UPDATE,DELETE ON lifecycle.port_reservations TO kl_config,kl_worker;
GRANT EXECUTE ON FUNCTION lifecycle.set_enabled TO kl_config,kl_worker;

GRANT SELECT(id,enabled,configuration,revision,bind_port),UPDATE(enabled,configuration,revision) ON public.channels TO kl_worker;
GRANT SELECT,INSERT ON lifecycle.snapshots TO kl_worker;
GRANT SELECT,INSERT,UPDATE ON lifecycle.host,lifecycle.channel_observations TO kl_worker;
GRANT SELECT,UPDATE(current_op,desired_state,disable_pending,generation) ON lifecycle.channel_intent TO kl_worker;
GRANT SELECT,INSERT,UPDATE(state,epoch,token) ON lifecycle.operations TO kl_worker;
GRANT USAGE ON SEQUENCE lifecycle.fence TO kl_worker;
GRANT EXECUTE ON FUNCTION lifecycle.worker_session,lifecycle.checked,lifecycle.release_runtime TO kl_worker;
