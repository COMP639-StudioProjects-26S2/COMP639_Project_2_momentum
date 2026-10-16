-- CMP2-65: remember dismissal for one specific subscription expiry.
-- Run after 003_premium_feature.sql on existing databases.

BEGIN;

ALTER TABLE user_subscriptions
    ADD COLUMN IF NOT EXISTS expiry_reminder_dismissed_for TIMESTAMPTZ;

COMMENT ON COLUMN user_subscriptions.expiry_reminder_dismissed_for IS
    'Expiry timestamp whose reminder the user dismissed; a later subscription period can remind again.';

COMMIT;
