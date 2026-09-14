-- Add per-user display timezone to an existing Momentum database.
BEGIN;
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS timezone VARCHAR(64) NOT NULL DEFAULT 'Pacific/Auckland';
COMMIT;
