-- DBA only, in a dedicated database, before connecting runtime roles.
DO $$
DECLARE fn regprocedure;
BEGIN
    EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC, kl_api, kl_supervisor, kl_authority, kl_auditor, kl_migrator',current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO kl_migrator, kl_api, kl_supervisor, kl_authority, kl_auditor',current_database());
    EXECUTE format('GRANT CREATE ON DATABASE %I TO kl_owner',current_database());
    FOR fn IN SELECT oid::regprocedure FROM pg_proc
              WHERE pronamespace='pg_catalog'::regnamespace
              AND proname ~ '^pg_(try_)?advisory_(xact_)?lock(_shared)?$'
    LOOP
        EXECUTE format('REVOKE EXECUTE ON FUNCTION %s FROM PUBLIC,kl_api,kl_supervisor,kl_auditor',fn);
    END LOOP;
END $$;
GRANT EXECUTE ON FUNCTION pg_catalog.pg_advisory_xact_lock(integer,integer) TO kl_config,kl_worker,kl_owner;
GRANT EXECUTE ON FUNCTION pg_catalog.pg_try_advisory_lock(integer,integer) TO kl_worker;
