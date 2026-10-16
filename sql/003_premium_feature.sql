-- Premium Features epic (CMP2-1), PostgreSQL 14+.
-- Apply after database_schema.sql (and after database_seed.sql on a seeded database).
-- This migration changes data structures and database rules; it does not create
-- checkout pages, process real payments, or store card numbers, expiry, or CVV.

BEGIN;

-- Approved NZD prices from Premium Features User Stories.docx. The GST-inclusive
-- amounts are authoritative: deriving them from the rounded ex-GST values would
-- change the approved quarterly price. Historical receipts store their own copy.
CREATE TABLE IF NOT EXISTS subscription_plans (
    plan_code VARCHAR(16) PRIMARY KEY,
    period_months SMALLINT NOT NULL CHECK (period_months > 0),
    discount_percent NUMERIC(5,2) NOT NULL CHECK (discount_percent BETWEEN 0 AND 100),
    price_excluding_gst NUMERIC(10,2) NOT NULL CHECK (price_excluding_gst >= 0),
    price_including_gst NUMERIC(10,2) NOT NULL CHECK (price_including_gst >= price_excluding_gst),
    currency CHAR(3) NOT NULL DEFAULT 'NZD' CHECK (currency = 'NZD'),
    is_available BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

INSERT INTO subscription_plans
    (plan_code, period_months, discount_percent, price_excluding_gst, price_including_gst)
VALUES
    ('monthly',   1,  0.00,  6.96,  8.00),
    ('quarterly', 3, 10.00, 18.78, 21.60),
    ('annual',   12, 25.00, 62.61, 72.00)
ON CONFLICT (plan_code) DO NOTHING;

-- One current account state per user. No row means Free. trial_used and the
-- original dates remain after expiry, so an account cannot begin another trial.
CREATE TABLE IF NOT EXISTS user_subscriptions (
    user_id BIGINT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    status VARCHAR(7) NOT NULL DEFAULT 'free'
        CHECK (status IN ('free', 'trial', 'premium')),
    trial_used BOOLEAN NOT NULL DEFAULT FALSE,
    trial_started_at TIMESTAMPTZ,
    trial_ends_at TIMESTAMPTZ,
    plan_code VARCHAR(16) REFERENCES subscription_plans(plan_code),
    period_started_at TIMESTAMPTZ,
    period_ends_at TIMESTAMPTZ,
    cancel_requested_at TIMESTAMPTZ,
    expiry_reminder_dismissed_for TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT user_subscriptions_trial_dates CHECK (
        (NOT trial_used AND trial_started_at IS NULL AND trial_ends_at IS NULL)
        OR (trial_used AND trial_started_at IS NOT NULL AND trial_ends_at > trial_started_at)
    ),
    CONSTRAINT user_subscriptions_paid_dates CHECK (
        (plan_code IS NULL AND period_started_at IS NULL AND period_ends_at IS NULL)
        OR (plan_code IS NOT NULL AND period_started_at IS NOT NULL
            AND period_ends_at > period_started_at)
    ),
    CONSTRAINT user_subscriptions_status_fields CHECK (
        (status <> 'trial' OR trial_used)
        AND (status = 'premium' OR plan_code IS NULL)
        AND (status <> 'premium' OR plan_code IS NOT NULL)
        AND (status = 'premium' OR cancel_requested_at IS NULL)
    )
);

CREATE OR REPLACE FUNCTION guard_trial_history()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.trial_used AND (
        NOT NEW.trial_used
        OR NEW.trial_started_at IS DISTINCT FROM OLD.trial_started_at
        OR NEW.trial_ends_at IS DISTINCT FROM OLD.trial_ends_at
    ) THEN
        RAISE EXCEPTION 'This account has already used its free trial';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS user_subscriptions_guard_trial ON user_subscriptions;
CREATE TRIGGER user_subscriptions_guard_trial
BEFORE UPDATE ON user_subscriptions
FOR EACH ROW EXECUTE FUNCTION guard_trial_history();

DROP TRIGGER IF EXISTS user_subscriptions_set_updated_at ON user_subscriptions;
CREATE TRIGGER user_subscriptions_set_updated_at
BEFORE UPDATE ON user_subscriptions
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- The expiry decision uses timestamps, even if the maintenance function below
-- has not run yet. All Premium-only actions should check this effective tier.
CREATE OR REPLACE FUNCTION subscription_tier_at(
    p_user_id BIGINT,
    p_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS TEXT LANGUAGE sql STABLE AS $$
    SELECT COALESCE((
        SELECT CASE
            WHEN status = 'premium' AND period_ends_at > p_at THEN 'premium'
            WHEN status = 'trial' AND trial_ends_at > p_at THEN 'trial'
            ELSE 'free'
        END
        FROM user_subscriptions
        WHERE user_id = p_user_id
    ), 'free');
$$;

-- Safe to call repeatedly from a scheduled job. It never deletes account,
-- project, membership, time-entry, or payment data.
CREATE OR REPLACE FUNCTION expire_subscriptions(
    p_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER LANGUAGE plpgsql AS $$
DECLARE changed_count INTEGER;
BEGIN
    UPDATE user_subscriptions
    SET status = 'free',
        plan_code = NULL,
        period_started_at = NULL,
        period_ends_at = NULL,
        cancel_requested_at = NULL
    WHERE (status = 'trial' AND trial_ends_at <= p_at)
       OR (status = 'premium' AND period_ends_at <= p_at);
    GET DIAGNOSTICS changed_count = ROW_COUNT;
    RETURN changed_count;
END;
$$;

-- Only completed simulated payments are recorded here. A failed attempt must
-- not insert a row. The browser must never send card details to this table.
-- (user_id, idempotency_key) prevents a retried checkout from making a second
-- completed payment. The application must reuse the same key for each retry.
CREATE TABLE IF NOT EXISTS subscription_payments (
    payment_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    plan_code VARCHAR(16) NOT NULL REFERENCES subscription_plans(plan_code),
    transaction_reference VARCHAR(80) NOT NULL UNIQUE,
    idempotency_key VARCHAR(128) NOT NULL,
    billing_country CHAR(2) NOT NULL
        CHECK (billing_country ~ '^[A-Z]{2}$'),
    period_months SMALLINT NOT NULL,
    discount_percent NUMERIC(5,2) NOT NULL,
    price_excluding_gst NUMERIC(10,2) NOT NULL,
    gst_rate NUMERIC(4,2) NOT NULL,
    gst_amount NUMERIC(10,2) NOT NULL,
    total_paid NUMERIC(10,2) NOT NULL,
    currency CHAR(3) NOT NULL DEFAULT 'NZD' CHECK (currency = 'NZD'),
    period_started_at TIMESTAMPTZ NOT NULL,
    period_ends_at TIMESTAMPTZ NOT NULL,
    completed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT subscription_payments_idempotent UNIQUE (user_id, idempotency_key),
    CONSTRAINT subscription_payments_amounts CHECK (
        price_excluding_gst >= 0 AND gst_amount >= 0
        AND total_paid = price_excluding_gst + gst_amount
        AND period_ends_at > period_started_at
        AND ((billing_country = 'NZ' AND gst_rate = 0.15)
             OR (billing_country <> 'NZ' AND gst_rate = 0 AND gst_amount = 0))
    )
);
CREATE INDEX IF NOT EXISTS subscription_payments_user_completed_index
    ON subscription_payments (user_id, completed_at DESC);

-- Server-side snapshot of the approved plan price. Checkout code supplies
-- user_id, plan_code, billing_country, transaction_reference and a stable
-- idempotency_key. It must insert the payment and activate the subscription in
-- one database transaction, after simulated payment validation succeeds.
CREATE OR REPLACE FUNCTION snapshot_subscription_payment()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE selected_plan subscription_plans%ROWTYPE;
BEGIN
    SELECT * INTO selected_plan
    FROM subscription_plans
    WHERE plan_code = NEW.plan_code AND is_available;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Subscription plan % is unavailable', NEW.plan_code;
    END IF;

    NEW.period_months := selected_plan.period_months;
    NEW.discount_percent := selected_plan.discount_percent;
    NEW.price_excluding_gst := selected_plan.price_excluding_gst;
    NEW.currency := selected_plan.currency;
    NEW.period_started_at := COALESCE(NEW.period_started_at, CURRENT_TIMESTAMP);
    NEW.period_ends_at := NEW.period_started_at
        + make_interval(months => selected_plan.period_months);
    IF NEW.billing_country = 'NZ' THEN
        NEW.gst_rate := 0.15;
        NEW.total_paid := selected_plan.price_including_gst;
        NEW.gst_amount := NEW.total_paid - NEW.price_excluding_gst;
    ELSE
        NEW.gst_rate := 0;
        NEW.gst_amount := 0;
        NEW.total_paid := NEW.price_excluding_gst;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS subscription_payments_snapshot_price ON subscription_payments;
CREATE TRIGGER subscription_payments_snapshot_price
BEFORE INSERT ON subscription_payments
FOR EACH ROW EXECUTE FUNCTION snapshot_subscription_payment();

-- Receipt values must not change when plan prices change later.
CREATE OR REPLACE FUNCTION prevent_completed_payment_change()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Completed payment receipts are immutable';
END;
$$;
DROP TRIGGER IF EXISTS subscription_payments_immutable ON subscription_payments;
CREATE TRIGGER subscription_payments_immutable
BEFORE UPDATE OR DELETE ON subscription_payments
FOR EACH ROW EXECUTE FUNCTION prevent_completed_payment_change();

-- These entry points serialize an account's changes on its users row. Reusing
-- a checkout key returns the original payment without extending the period.
CREATE OR REPLACE FUNCTION start_premium_trial(p_user_id BIGINT)
RETURNS TIMESTAMPTZ LANGUAGE plpgsql AS $$
DECLARE current_subscription user_subscriptions%ROWTYPE;
        trial_end TIMESTAMPTZ;
BEGIN
    PERFORM 1 FROM users WHERE user_id = p_user_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'User % does not exist', p_user_id; END IF;
    SELECT * INTO current_subscription FROM user_subscriptions
    WHERE user_id = p_user_id FOR UPDATE;
    IF FOUND THEN
        IF current_subscription.status = 'trial'
           AND current_subscription.trial_ends_at > CURRENT_TIMESTAMP THEN
            RETURN current_subscription.trial_ends_at;
        END IF;
        IF current_subscription.trial_used THEN
            RAISE EXCEPTION 'This account has already used its free trial';
        END IF;
        IF subscription_tier_at(p_user_id) = 'premium' THEN
            RAISE EXCEPTION 'Premium account cannot start a free trial';
        END IF;
    END IF;
    trial_end := CURRENT_TIMESTAMP + INTERVAL '1 month';
    INSERT INTO user_subscriptions
        (user_id, status, trial_used, trial_started_at, trial_ends_at)
    VALUES (p_user_id, 'trial', TRUE, CURRENT_TIMESTAMP, trial_end)
    ON CONFLICT (user_id) DO UPDATE
    SET status = 'trial', trial_used = TRUE,
        trial_started_at = EXCLUDED.trial_started_at,
        trial_ends_at = EXCLUDED.trial_ends_at;
    RETURN trial_end;
END;
$$;

CREATE OR REPLACE FUNCTION complete_simulated_subscription_purchase(
    p_user_id BIGINT,
    p_plan_code VARCHAR(16),
    p_billing_country CHAR(2),
    p_transaction_reference VARCHAR(80),
    p_idempotency_key VARCHAR(128)
)
RETURNS BIGINT LANGUAGE plpgsql AS $$
DECLARE existing_payment_id BIGINT;
        new_payment subscription_payments%ROWTYPE;
BEGIN
    -- The application validates a fictional card before calling this function.
    -- Card data must never be passed to PostgreSQL or written to logs.
    PERFORM 1 FROM users WHERE user_id = p_user_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'User % does not exist', p_user_id; END IF;
    SELECT payment_id INTO existing_payment_id FROM subscription_payments
    WHERE user_id = p_user_id AND idempotency_key = p_idempotency_key;
    IF FOUND THEN RETURN existing_payment_id; END IF;
    IF subscription_tier_at(p_user_id) = 'premium' THEN
        RAISE EXCEPTION 'An active Premium period already exists';
    END IF;

    INSERT INTO subscription_payments
        (user_id, plan_code, billing_country, transaction_reference,
         idempotency_key)
    VALUES (p_user_id, p_plan_code, p_billing_country,
            p_transaction_reference, p_idempotency_key)
    RETURNING * INTO new_payment;

    INSERT INTO user_subscriptions
        (user_id, status, plan_code, period_started_at, period_ends_at)
    VALUES (p_user_id, 'premium', p_plan_code,
            new_payment.period_started_at, new_payment.period_ends_at)
    ON CONFLICT (user_id) DO UPDATE
    SET status = 'premium', plan_code = EXCLUDED.plan_code,
        period_started_at = EXCLUDED.period_started_at,
        period_ends_at = EXCLUDED.period_ends_at,
        cancel_requested_at = NULL;
    RETURN new_payment.payment_id;
END;
$$;

CREATE OR REPLACE FUNCTION complete_simulated_subscription_renewal(
    p_user_id BIGINT,
    p_plan_code VARCHAR(16),
    p_billing_country CHAR(2),
    p_transaction_reference VARCHAR(80),
    p_idempotency_key VARCHAR(128)
)
RETURNS BIGINT LANGUAGE plpgsql AS $$
DECLARE existing_payment_id BIGINT;
        current_subscription user_subscriptions%ROWTYPE;
        new_payment subscription_payments%ROWTYPE;
BEGIN
    -- Serialize purchase and renewal attempts for this account.
    PERFORM 1 FROM users WHERE user_id = p_user_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'User % does not exist', p_user_id; END IF;

    -- A repeated confirmation returns its original payment without extending
    -- the subscription for a second time.
    SELECT payment_id INTO existing_payment_id FROM subscription_payments
    WHERE user_id = p_user_id AND idempotency_key = p_idempotency_key;
    IF FOUND THEN RETURN existing_payment_id; END IF;

    SELECT * INTO current_subscription FROM user_subscriptions
    WHERE user_id = p_user_id FOR UPDATE;
    IF NOT FOUND OR current_subscription.status <> 'premium'
       OR current_subscription.period_ends_at IS NULL
       OR current_subscription.period_ends_at <= CURRENT_TIMESTAMP THEN
        RAISE EXCEPTION 'An active Premium subscription is required for renewal';
    END IF;

    -- Start the renewal at the existing paid-through timestamp. The payment
    -- trigger calculates the price and new end date from the selected plan.
    INSERT INTO subscription_payments
        (user_id, plan_code, billing_country, transaction_reference,
         idempotency_key, period_started_at)
    VALUES (p_user_id, p_plan_code, p_billing_country,
            p_transaction_reference, p_idempotency_key,
            current_subscription.period_ends_at)
    RETURNING * INTO new_payment;

    -- A successful renewal also reverses a scheduled cancellation.
    UPDATE user_subscriptions
    SET status = 'premium',
        plan_code = p_plan_code,
        period_started_at = COALESCE(
            period_started_at, new_payment.period_started_at
        ),
        period_ends_at = new_payment.period_ends_at,
        cancel_requested_at = NULL
    WHERE user_id = p_user_id;

    RETURN new_payment.payment_id;
END;
$$;

CREATE OR REPLACE FUNCTION cancel_premium_at_period_end(p_user_id BIGINT)
RETURNS TIMESTAMPTZ LANGUAGE plpgsql AS $$
DECLARE paid_end TIMESTAMPTZ;
BEGIN
    UPDATE user_subscriptions
    SET cancel_requested_at = COALESCE(cancel_requested_at, CURRENT_TIMESTAMP)
    WHERE user_id = p_user_id AND status = 'premium'
      AND period_ends_at > CURRENT_TIMESTAMP
    RETURNING period_ends_at INTO paid_end;
    IF NOT FOUND THEN RAISE EXCEPTION 'No active Premium period to cancel'; END IF;
    RETURN paid_end;
END;
$$;

ALTER TABLE projects ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ;
ALTER TABLE projects ADD COLUMN IF NOT EXISTS archived_by_user_id BIGINT
    REFERENCES users(user_id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS projects_active_index
    ON projects (project_id) WHERE archived_at IS NULL;

-- Any INSERT path (timer, manual entry, copy) is blocked for an archived
-- project. Existing entries can still be read or edited without moving them.
CREATE OR REPLACE FUNCTION prevent_entry_in_archived_project()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE target_archived_at TIMESTAMPTZ;
BEGIN
    IF TG_OP = 'INSERT' OR NEW.project_id IS DISTINCT FROM OLD.project_id THEN
        -- Share lock serializes the check with an archive/restore update.
        SELECT archived_at INTO target_archived_at FROM projects
        WHERE project_id = NEW.project_id FOR SHARE;
        IF target_archived_at IS NOT NULL THEN
            RAISE EXCEPTION 'Cannot add or move a time entry into an archived project';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS time_entries_block_archived_project ON time_entries;
CREATE TRIGGER time_entries_block_archived_project
BEFORE INSERT OR UPDATE OF project_id ON time_entries
FOR EACH ROW EXECUTE FUNCTION prevent_entry_in_archived_project();

-- Free owners can add at most five active projects. Locking their users row
-- serializes simultaneous owner assignments. Existing projects remain after
-- downgrade; the rule blocks only a new project or a restore over the limit.
CREATE OR REPLACE FUNCTION enforce_free_project_limit_on_owner()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE old_project_id BIGINT; active_count INTEGER;
BEGIN
    IF NEW.role <> 'owner' THEN RETURN NEW; END IF;
    IF EXISTS (SELECT 1 FROM projects
               WHERE project_id = NEW.project_id AND archived_at IS NOT NULL) THEN
        RETURN NEW;
    END IF;
    old_project_id := NULL;
    IF TG_OP = 'UPDATE' THEN
        IF OLD.role = 'owner' AND OLD.user_id = NEW.user_id
           AND OLD.project_id = NEW.project_id THEN
            RETURN NEW;
        END IF;
        old_project_id := OLD.project_id;
    END IF;

    PERFORM 1 FROM users WHERE user_id = NEW.user_id FOR UPDATE;
    IF subscription_tier_at(NEW.user_id) = 'free' THEN
        SELECT COUNT(*) INTO active_count
        FROM project_members AS pm
        JOIN projects AS p ON p.project_id = pm.project_id
        WHERE pm.user_id = NEW.user_id AND pm.role = 'owner'
          AND p.archived_at IS NULL
          AND (old_project_id IS NULL OR pm.project_id <> old_project_id);
        IF active_count >= 5 THEN
            RAISE EXCEPTION 'Free accounts may own at most five active projects';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS project_members_free_project_limit ON project_members;
CREATE TRIGGER project_members_free_project_limit
BEFORE INSERT OR UPDATE OF project_id, user_id, role ON project_members
FOR EACH ROW EXECUTE FUNCTION enforce_free_project_limit_on_owner();

CREATE OR REPLACE FUNCTION enforce_free_project_limit_on_restore()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE owner_id BIGINT; active_count INTEGER;
BEGIN
    IF OLD.archived_at IS NOT NULL AND NEW.archived_at IS NULL THEN
        SELECT user_id INTO owner_id FROM project_members
        WHERE project_id = NEW.project_id AND role = 'owner';
        IF owner_id IS NOT NULL THEN
            PERFORM 1 FROM users WHERE user_id = owner_id FOR UPDATE;
            IF subscription_tier_at(owner_id) = 'free' THEN
                SELECT COUNT(*) INTO active_count
                FROM project_members AS pm
                JOIN projects AS p ON p.project_id = pm.project_id
                WHERE pm.user_id = owner_id AND pm.role = 'owner'
                  AND p.archived_at IS NULL;
                IF active_count >= 5 THEN
                    RAISE EXCEPTION 'Archive another project before restoring this one';
                END IF;
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS projects_free_restore_limit ON projects;
CREATE TRIGGER projects_free_restore_limit
BEFORE UPDATE OF archived_at ON projects
FOR EACH ROW EXECUTE FUNCTION enforce_free_project_limit_on_restore();

-- Pending invitations reserve a member slot. This follows the recommendation
-- in the epic document; confirm this open Product Owner decision before launch.
CREATE TABLE IF NOT EXISTS project_member_invitations (
    invitation_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    project_id BIGINT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    invited_email VARCHAR(254) NOT NULL CHECK (btrim(invited_email) <> ''),
    role project_role NOT NULL CHECK (role <> 'owner'),
    status VARCHAR(8) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'accepted', 'revoked')),
    invited_by_user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS project_member_invitations_pending_unique
    ON project_member_invitations (project_id, LOWER(invited_email))
    WHERE status = 'pending';
DROP TRIGGER IF EXISTS project_member_invitations_set_updated_at ON project_member_invitations;
CREATE TRIGGER project_member_invitations_set_updated_at
BEFORE UPDATE ON project_member_invitations
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE OR REPLACE FUNCTION enforce_free_member_limit()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE owner_id BIGINT; other_count INTEGER; pending_count INTEGER;
        member_email VARCHAR(254);
BEGIN
    IF NEW.role = 'owner' THEN RETURN NEW; END IF;
    IF TG_OP = 'UPDATE' THEN
        IF OLD.project_id = NEW.project_id AND OLD.user_id = NEW.user_id THEN
            RETURN NEW; -- Viewer/collaborator role changes do not add a member.
        END IF;
    END IF;

    PERFORM 1 FROM projects WHERE project_id = NEW.project_id FOR UPDATE;
    SELECT user_id INTO owner_id FROM project_members
    WHERE project_id = NEW.project_id AND role = 'owner';
    IF owner_id IS NULL THEN
        RAISE EXCEPTION 'Add the project owner before adding other members';
    END IF;
    IF subscription_tier_at(owner_id) <> 'free' THEN RETURN NEW; END IF;

    SELECT email INTO member_email FROM users WHERE user_id = NEW.user_id;
    SELECT COUNT(*) INTO other_count FROM project_members
    WHERE project_id = NEW.project_id AND role <> 'owner';
    SELECT COUNT(*) INTO pending_count FROM project_member_invitations
    WHERE project_id = NEW.project_id AND status = 'pending'
      AND LOWER(invited_email) <> LOWER(member_email);
    IF other_count + pending_count >= 5 THEN
        RAISE EXCEPTION 'You have reached the Free plan limit of five other project members. Remove a member or cancel a pending invitation before adding another one, or use a Trial/Premium plan.';
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS project_members_free_member_limit ON project_members;
CREATE TRIGGER project_members_free_member_limit
BEFORE INSERT OR UPDATE OF project_id, user_id, role ON project_members
FOR EACH ROW EXECUTE FUNCTION enforce_free_member_limit();

CREATE OR REPLACE FUNCTION enforce_free_invitation_limit()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE owner_id BIGINT; other_count INTEGER; pending_count INTEGER;
BEGIN
    IF NEW.status <> 'pending' THEN RETURN NEW; END IF;
    IF TG_OP = 'UPDATE' THEN
        IF OLD.status = 'pending' AND OLD.project_id = NEW.project_id
           AND LOWER(OLD.invited_email) = LOWER(NEW.invited_email) THEN
            RETURN NEW;
        END IF;
    END IF;

    PERFORM 1 FROM projects WHERE project_id = NEW.project_id FOR UPDATE;
    SELECT user_id INTO owner_id FROM project_members
    WHERE project_id = NEW.project_id AND role = 'owner';
    IF owner_id IS NULL THEN
        RAISE EXCEPTION 'Add the project owner before inviting members';
    END IF;
    IF subscription_tier_at(owner_id) <> 'free' THEN RETURN NEW; END IF;
    IF EXISTS (
        SELECT 1 FROM project_members AS pm
        JOIN users AS u ON u.user_id = pm.user_id
        WHERE pm.project_id = NEW.project_id
          AND LOWER(u.email) = LOWER(NEW.invited_email)
    ) THEN
        RAISE EXCEPTION 'This user is already a project member';
    END IF;

    SELECT COUNT(*) INTO other_count FROM project_members
    WHERE project_id = NEW.project_id AND role <> 'owner';
    SELECT COUNT(*) INTO pending_count FROM project_member_invitations
    WHERE project_id = NEW.project_id AND status = 'pending';
    IF other_count + pending_count >= 5 THEN
        RAISE EXCEPTION 'You have reached the Free plan limit of five other project members. Remove a member or cancel a pending invitation before adding another one, or use a Trial/Premium plan.';
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS project_member_invitations_free_limit ON project_member_invitations;
CREATE TRIGGER project_member_invitations_free_limit
BEFORE INSERT OR UPDATE OF project_id, invited_email, status ON project_member_invitations
FOR EACH ROW EXECUTE FUNCTION enforce_free_invitation_limit();

-- Call this from every project/report export endpoint before querying rows.
-- The date difference is inclusive, so exactly 31 calendar days is allowed.
-- It preserves the existing Project 1 rule that only owners/collaborators export.
CREATE OR REPLACE FUNCTION assert_export_allowed(
    p_user_id BIGINT, p_project_ids BIGINT[], p_start_date DATE, p_end_date DATE
)
RETURNS VOID LANGUAGE plpgsql STABLE AS $$
DECLARE project_count INTEGER;
BEGIN
    IF p_start_date IS NULL OR p_end_date IS NULL OR p_end_date < p_start_date THEN
        RAISE EXCEPTION 'Select a valid export date range';
    END IF;
    SELECT COUNT(DISTINCT project_id) INTO project_count
    FROM UNNEST(p_project_ids) AS selected(project_id);
    IF project_count = 0 THEN
        RAISE EXCEPTION 'Select at least one project to export';
    END IF;
    IF EXISTS (
        SELECT 1 FROM UNNEST(p_project_ids) AS selected(project_id)
        WHERE NOT EXISTS (
            SELECT 1 FROM project_members AS pm
            WHERE pm.project_id = selected.project_id
              AND pm.user_id = p_user_id
              AND pm.role IN ('owner', 'collaborator')
        )
    ) THEN
        RAISE EXCEPTION 'Export includes a project the user cannot export';
    END IF;
    IF subscription_tier_at(p_user_id) = 'free'
       AND (project_count <> 1 OR p_end_date - p_start_date + 1 > 31) THEN
        RAISE EXCEPTION 'Free accounts may export one project and at most 31 days';
    END IF;
END;
$$;

COMMIT;
