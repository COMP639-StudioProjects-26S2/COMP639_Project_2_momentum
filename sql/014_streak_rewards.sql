-- CMP2-62: run after the base schema and earlier migrations on all installations.
BEGIN;
CREATE TABLE IF NOT EXISTS reward_wallets (
    user_id BIGINT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    balance INTEGER NOT NULL DEFAULT 0 CHECK (balance >= 0),
    equipped_border VARCHAR(32)
);
CREATE TABLE IF NOT EXISTS owned_profile_borders (
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    border_key VARCHAR(32) NOT NULL,
    purchased_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, border_key)
);
CREATE TABLE IF NOT EXISTS coin_transactions (
    transaction_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    amount INTEGER NOT NULL CHECK (amount <> 0),
    description TEXT NOT NULL,
    streak_start DATE,
    milestone INTEGER,
    milestone_date DATE,
    border_key VARCHAR(32),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK ((amount > 0 AND streak_start IS NOT NULL AND milestone > 0
            AND milestone_date IS NOT NULL AND border_key IS NULL)
        OR (amount < 0 AND border_key IS NOT NULL AND streak_start IS NULL
            AND milestone IS NULL AND milestone_date IS NULL)),
    UNIQUE (user_id, streak_start, milestone),
    UNIQUE (user_id, milestone_date, milestone),
    UNIQUE (user_id, border_key)
);
CREATE INDEX IF NOT EXISTS coin_transactions_history
    ON coin_transactions (user_id, transaction_id DESC);
-- An equipped border must belong to the same user.
DO $$ BEGIN
    ALTER TABLE reward_wallets ADD CONSTRAINT equipped_border_owned
        FOREIGN KEY (user_id, equipped_border)
        REFERENCES owned_profile_borders(user_id, border_key);
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

-- Development reward test accounts. Password for each: Momentum123!
-- Dates are relative to execution in Pacific/Auckland; weekends are skipped.
-- Existing accounts are left intact, including purchases and test progress.
-- After the funding block below: full 1175 coins; basic 320; streak test 0.
-- Each starts with a two-weekday streak ending on the previous weekday.
DO $$
DECLARE
    account_name TEXT;
    account_id BIGINT;
    test_project_id BIGINT;
    historical_length INTEGER;
    prior_days DATE[];
    milestone_days INTEGER;
    coin_amount INTEGER;
    day_value DATE;
BEGIN
    SELECT ARRAY_AGG(local_day ORDER BY local_day DESC) INTO prior_days
    FROM (
        SELECT ((CURRENT_TIMESTAMP AT TIME ZONE 'Pacific/Auckland')::DATE - n) AS local_day
        FROM GENERATE_SERIES(1, 60) n
        WHERE EXTRACT(ISODOW FROM
            ((CURRENT_TIMESTAMP AT TIME ZONE 'Pacific/Auckland')::DATE - n)) BETWEEN 1 AND 5
    ) weekdays;

    FOREACH account_name IN ARRAY ARRAY['reward_shop_full', 'reward_shop_basic', 'reward_streak_test']
    LOOP
        SELECT user_id INTO account_id FROM users WHERE LOWER(username) = account_name;
        IF FOUND THEN
            -- Upgrade fixtures created by an earlier run without resetting data.
            IF NOT EXISTS (SELECT 1 FROM user_subscriptions WHERE user_id = account_id) THEN
                PERFORM start_premium_trial(account_id);
            END IF;
            CONTINUE;
        END IF;
        historical_length := CASE account_name
            WHEN 'reward_shop_full' THEN 10 WHEN 'reward_shop_basic' THEN 5 ELSE 0 END;
        INSERT INTO users (username, email, password_hash, first_name, last_name, timezone, description)
        VALUES (account_name, account_name || '@momentum.local',
            'scrypt:32768:8:1$3X8XOnaAb5ewlqds$300b822d20ba59d8ef7f34bbf7e53ac10fe2845bae4abb5c47c8148df8beb5284cc7b264304f4539aa30610673d7ad5a6ef80a0bb87951d05919e3faaccc2179',
            'Reward', 'Tester', 'Pacific/Auckland', 'Dedicated reward-shop development test account.')
        RETURNING user_id INTO account_id;
        PERFORM start_premium_trial(account_id);

        INSERT INTO projects (name, description)
        VALUES ('Reward testing workspace', 'Log a completed entry today to reach the three-weekday milestone.')
        RETURNING project_id INTO test_project_id;
        INSERT INTO project_members (project_id, user_id, role)
        VALUES (test_project_id, account_id, 'owner');

        -- Historical streaks fund purchases without advancing the current streak.
        FOR day_value IN
            SELECT d FROM UNNEST(prior_days) WITH ORDINALITY AS dates(d, position)
            WHERE position <= 2 OR
                (historical_length > 0 AND position BETWEEN 8 AND 7 + historical_length)
        LOOP
            INSERT INTO time_entries
                (project_id, user_id, start_timestamp, end_timestamp, activity, description)
            VALUES (test_project_id, account_id,
                (day_value + TIME '09:00') AT TIME ZONE 'Pacific/Auckland',
                (day_value + TIME '09:30') AT TIME ZONE 'Pacific/Auckland',
                'Reward streak test', 'Completed qualifying weekday entry for reward testing.');
        END LOOP;

        INSERT INTO reward_wallets (user_id, balance) VALUES (account_id, 0);
        IF historical_length > 0 THEN
            FOREACH milestone_days IN ARRAY ARRAY[3, 5, 10] LOOP
                IF milestone_days > historical_length THEN CONTINUE; END IF;
                coin_amount := CASE milestone_days WHEN 3 THEN 25 WHEN 5 THEN 60 ELSE 150 END;
                INSERT INTO coin_transactions
                    (user_id, amount, description, streak_start, milestone, milestone_date)
                VALUES (account_id, coin_amount, milestone_days || '-weekday streak milestone',
                    prior_days[7 + historical_length], milestone_days,
                    prior_days[8 + historical_length - milestone_days]);
                UPDATE reward_wallets SET balance = balance + coin_amount WHERE user_id = account_id;
            END LOOP;
        END IF;
    END LOOP;
END $$;

-- One-time additional historical streaks fund the expanded border collection.
-- Applies to newly created and previously seeded demo accounts. Purchases,
-- equipped borders, and the current streak are preserved on every rerun.
DO $$
DECLARE
    demo RECORD;
    run_number INTEGER;
    anchor_date DATE;
    run_dates DATE[];
    entry_date DATE;
    milestone_days INTEGER;
    amount_value INTEGER;
BEGIN
    FOR demo IN
        SELECT u.user_id, u.username, MIN(pm.project_id) AS project_id,
            (SELECT MIN((te.start_timestamp AT TIME ZONE 'Pacific/Auckland')::DATE)
             FROM time_entries te WHERE te.user_id = u.user_id) AS oldest_date
        FROM users u
        JOIN project_members pm ON pm.user_id = u.user_id AND pm.role = 'owner'
        JOIN projects p ON p.project_id = pm.project_id AND p.name = 'Reward testing workspace'
        WHERE u.username IN ('reward_shop_full', 'reward_shop_basic')
        GROUP BY u.user_id, u.username
    LOOP
        IF EXISTS (SELECT 1 FROM coin_transactions WHERE user_id = demo.user_id
                   AND description LIKE 'Demo border collection funding v2:%') THEN
            CONTINUE;
        END IF;
        PERFORM 1 FROM reward_wallets WHERE user_id = demo.user_id FOR UPDATE;
        FOR run_number IN 1..(CASE demo.username WHEN 'reward_shop_full' THEN 4 ELSE 1 END)
        LOOP
            anchor_date := demo.oldest_date - run_number * 21;
            SELECT ARRAY_AGG(day_date ORDER BY day_date) INTO run_dates
            FROM (
                SELECT anchor_date - n AS day_date FROM GENERATE_SERIES(0, 20) n
                WHERE EXTRACT(ISODOW FROM anchor_date - n) BETWEEN 1 AND 5
                ORDER BY day_date DESC LIMIT 10
            ) days;
            FOREACH entry_date IN ARRAY run_dates LOOP
                INSERT INTO time_entries
                    (project_id, user_id, start_timestamp, end_timestamp, activity, description)
                VALUES (demo.project_id, demo.user_id,
                    (entry_date + TIME '09:00') AT TIME ZONE 'Pacific/Auckland',
                    (entry_date + TIME '09:30') AT TIME ZONE 'Pacific/Auckland',
                    'Reward shop demo funding', 'Historical qualifying entry for border collection testing.');
            END LOOP;
            FOREACH milestone_days IN ARRAY ARRAY[3, 5, 10] LOOP
                amount_value := CASE milestone_days WHEN 3 THEN 25 WHEN 5 THEN 60 ELSE 150 END;
                INSERT INTO coin_transactions
                    (user_id, amount, description, streak_start, milestone, milestone_date)
                VALUES (demo.user_id, amount_value,
                    'Demo border collection funding v2: ' || milestone_days || '-weekday streak milestone',
                    run_dates[1], milestone_days, run_dates[milestone_days]);
                UPDATE reward_wallets SET balance = balance + amount_value WHERE user_id = demo.user_id;
            END LOOP;
        END LOOP;
    END LOOP;
END $$;
COMMIT;
