CREATE TABLE channels (
    id uuid PRIMARY KEY,
    slot smallint NOT NULL UNIQUE CHECK (slot BETWEEN 1 AND 10),
    configuration jsonb NOT NULL,
    bind_port integer NOT NULL CHECK (bind_port BETWEEN 1024 AND 65535),
    enabled boolean NOT NULL,
    revision bigint NOT NULL DEFAULT 1 CHECK (revision > 0),
    passphrase_ciphertext bytea,
    CHECK (configuration ?& ARRAY['bind_port','enabled']),
    CHECK ((configuration->>'bind_port')::integer = bind_port),
    CHECK ((configuration->>'enabled')::boolean = enabled)
);

-- Each enabled binding owns the UDP port across IPv4 addresses, including wildcard.
CREATE UNIQUE INDEX channels_enabled_udp_port ON channels (bind_port) WHERE enabled;

CREATE TABLE channel_audit (
    channel_id uuid NOT NULL REFERENCES channels(id),
    revision bigint NOT NULL,
    actor text NOT NULL,
    changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    configuration jsonb NOT NULL,
    passphrase_action text NOT NULL CHECK (passphrase_action IN ('unchanged','set','cleared')),
    PRIMARY KEY (channel_id, revision)
);
