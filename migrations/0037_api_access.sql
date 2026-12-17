CREATE SEQUENCE IF NOT EXISTS api_token_id_seq START 1;

CREATE TABLE IF NOT EXISTS api_tokens (
    id INTEGER PRIMARY KEY DEFAULT nextval('api_token_id_seq'),
    user_id INTEGER NOT NULL,
    digest VARCHAR NOT NULL UNIQUE,
    label VARCHAR NOT NULL,
    scopes VARCHAR[] NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS api_create_requests (
    user_id INTEGER NOT NULL,
    path VARCHAR NOT NULL,
    request_key VARCHAR NOT NULL,
    fingerprint VARCHAR NOT NULL,
    location VARCHAR NOT NULL,
    response JSON NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL DEFAULT (current_timestamp + INTERVAL '24 hours'),
    PRIMARY KEY (user_id, path, request_key)
);
