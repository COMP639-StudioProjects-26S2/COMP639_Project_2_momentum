-- Premium renewal support for active paid subscriptions.
-- Run after 003_premium_feature.sql on existing databases.

BEGIN;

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

COMMIT;
