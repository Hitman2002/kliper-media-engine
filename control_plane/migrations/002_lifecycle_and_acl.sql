ALTER TABLE channels ADD COLUMN desired_state text NOT NULL DEFAULT 'stopped'
    CHECK (desired_state IN ('stopped', 'running'));

-- Fence all legacy intent, keep historical audit rows intact, and invalidate old ETags.
UPDATE channels
SET configuration = (configuration - 'desired_state') || jsonb_build_object(
        'allowed_cidrs', CASE
            WHEN configuration->>'mode' = 'listener'
                 AND (configuration->>'bind_host')::inet <<= inet '127.0.0.0/8'
            THEN '["127.0.0.1/32"]'::jsonb
            ELSE '[]'::jsonb
        END,
        'allow_public_cidr', false
    ),
    revision = revision + 1;

INSERT INTO channel_audit (channel_id, revision, actor, configuration, passphrase_action)
SELECT id, revision, 'migration-002', configuration, 'unchanged' FROM channels;

ALTER TABLE channels ADD CONSTRAINT configuration_excludes_lifecycle
    CHECK (NOT configuration ? 'desired_state');
