-- Self sign-up (QC6_SIGNUP_DOMAINS): a sign-up waits here until its e-mail link is opened. The password is already
-- hashed (Argon2id); the token is stored only as its SHA-256.
CREATE TABLE IF NOT EXISTS signups (
    token_hash     TEXT PRIMARY KEY,
    email          TEXT NOT NULL,
    password_hash  TEXT NOT NULL,
    expires_at     TIMESTAMPTZ NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS signups_email ON signups (lower(email));
