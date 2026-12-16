-- DBA only. Run once in a dedicated cluster, before migration.
CREATE ROLE kl_owner NOLOGIN;
CREATE ROLE kl_config NOLOGIN;
CREATE ROLE kl_worker NOLOGIN;
CREATE ROLE kl_migrator LOGIN NOINHERIT;
CREATE ROLE kl_api LOGIN;
CREATE ROLE kl_supervisor LOGIN;
CREATE ROLE kl_authority LOGIN;
CREATE ROLE kl_auditor LOGIN;
GRANT kl_config, kl_worker TO kl_owner;
GRANT kl_owner TO kl_migrator;
DO $$
BEGIN
    EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO kl_migrator, kl_api, kl_supervisor, kl_authority, kl_auditor', current_database());
    EXECUTE format('GRANT CREATE ON DATABASE %I TO kl_owner', current_database());
END $$;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT CREATE, USAGE ON SCHEMA public TO kl_owner;
ALTER TABLE IF EXISTS public.schema_migrations OWNER TO kl_owner;
ALTER TABLE IF EXISTS public.channels OWNER TO kl_owner;
ALTER TABLE IF EXISTS public.channel_audit OWNER TO kl_owner;
