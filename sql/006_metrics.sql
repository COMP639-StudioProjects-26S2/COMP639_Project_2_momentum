-- Metrics epic database foundation, PostgreSQL 14+.
-- Run after database_schema.sql and migrations 001 through 005.
--
-- This migration is safe to run more than once. It stores user-owned Metric
-- definitions, actual values recorded against normal time entries, and the
-- optional Metric target used to estimate a to-do task. Productivity rates and
-- Best/Average/Worst estimates are derived from these records and are not
-- duplicated in stored summary tables.

BEGIN;

CREATE TABLE IF NOT EXISTS metric_definitions (
    metric_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    name VARCHAR(100) NOT NULL,
    unit VARCHAR(40) NOT NULL,
    description TEXT,
    archived_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT metric_definitions_name_not_blank CHECK (btrim(name) <> ''),
    CONSTRAINT metric_definitions_unit_not_blank CHECK (btrim(unit) <> '')
);

-- A user cannot create another spelling/case variant of an existing Metric.
-- Keeping archived names reserved also keeps historical reports unambiguous.
CREATE UNIQUE INDEX IF NOT EXISTS metric_definitions_user_name_ci_unique
    ON metric_definitions (user_id, LOWER(btrim(name)));

CREATE INDEX IF NOT EXISTS metric_definitions_user_active_name_index
    ON metric_definitions (user_id, LOWER(name), metric_id)
    WHERE archived_at IS NULL;

DROP TRIGGER IF EXISTS metric_definitions_set_updated_at ON metric_definitions;
CREATE TRIGGER metric_definitions_set_updated_at
BEFORE UPDATE ON metric_definitions
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- CMP2-43 and CMP2-48: definitions remain readable after expiry, while every
-- create/edit/archive/delete mutation is limited to active Trial/Premium users.
CREATE OR REPLACE FUNCTION enforce_metric_definition_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE owner_id BIGINT;
BEGIN
    IF TG_OP = 'DELETE' THEN
        owner_id := OLD.user_id;
    ELSE
        owner_id := NEW.user_id;
    END IF;

    IF TG_OP = 'UPDATE' AND NEW.user_id IS DISTINCT FROM OLD.user_id THEN
        RAISE EXCEPTION 'A Metric cannot be transferred to another user';
    END IF;

    IF subscription_tier_at(owner_id) NOT IN ('trial', 'premium') THEN
        RAISE EXCEPTION
            'An active Trial or Premium subscription is required to manage Metrics';
    END IF;

    IF TG_OP = 'DELETE' AND (
        EXISTS (
            SELECT 1
            FROM time_entry_metric_values
            WHERE metric_id = OLD.metric_id
        )
        OR EXISTS (
            SELECT 1
            FROM todo_task_metric_targets
            WHERE metric_id = OLD.metric_id
        )
    ) THEN
        RAISE EXCEPTION
            'A Metric with historical records must be archived instead of deleted';
    END IF;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

-- One value per Metric per time entry. The value is the actual measured output;
-- planned task targets are stored separately and never become actual results
-- unless the application explicitly inserts a value when completing the task.
CREATE TABLE IF NOT EXISTS time_entry_metric_values (
    time_entry_id BIGINT NOT NULL
        REFERENCES time_entries(time_entry_id) ON DELETE CASCADE,
    metric_id BIGINT NOT NULL
        REFERENCES metric_definitions(metric_id) ON DELETE RESTRICT,
    value NUMERIC(18,4) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (time_entry_id, metric_id),
    CONSTRAINT time_entry_metric_values_positive CHECK (value > 0)
);

CREATE INDEX IF NOT EXISTS time_entry_metric_values_metric_history_index
    ON time_entry_metric_values (metric_id, time_entry_id DESC);

DROP TRIGGER IF EXISTS time_entry_metric_values_set_updated_at
    ON time_entry_metric_values;
CREATE TRIGGER time_entry_metric_values_set_updated_at
BEFORE UPDATE ON time_entry_metric_values
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE OR REPLACE FUNCTION enforce_time_entry_metric_value()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE target_time_entry_id BIGINT;
        target_metric_id BIGINT;
        entry_user_id BIGINT;
        metric_user_id BIGINT;
        metric_archived_at TIMESTAMPTZ;
BEGIN
    IF TG_OP = 'DELETE' THEN
        target_time_entry_id := OLD.time_entry_id;
        target_metric_id := OLD.metric_id;
    ELSE
        target_time_entry_id := NEW.time_entry_id;
        target_metric_id := NEW.metric_id;
    END IF;

    SELECT user_id
    INTO entry_user_id
    FROM time_entries
    WHERE time_entry_id = target_time_entry_id;

    SELECT user_id, archived_at
    INTO metric_user_id, metric_archived_at
    FROM metric_definitions
    WHERE metric_id = target_metric_id;

    IF entry_user_id IS NULL OR metric_user_id IS NULL THEN
        RAISE EXCEPTION 'The Time Entry or Metric does not exist';
    END IF;

    IF entry_user_id <> metric_user_id THEN
        RAISE EXCEPTION
            'A user can attach only their own Metric to their own Time Entry';
    END IF;

    IF subscription_tier_at(entry_user_id) NOT IN ('trial', 'premium') THEN
        RAISE EXCEPTION
            'An active Trial or Premium subscription is required to change Metric values';
    END IF;

    -- Existing values for an archived Metric remain historical and may be
    -- removed, but an archived Metric cannot be newly selected or substituted.
    IF TG_OP = 'INSERT'
       OR (
           TG_OP = 'UPDATE'
           AND (
               NEW.metric_id IS DISTINCT FROM OLD.metric_id
               OR NEW.time_entry_id IS DISTINCT FROM OLD.time_entry_id
           )
       ) THEN
        IF metric_archived_at IS NOT NULL THEN
            RAISE EXCEPTION 'An archived Metric cannot be selected for new data';
        END IF;
    END IF;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS time_entry_metric_values_validate
    ON time_entry_metric_values;
CREATE TRIGGER time_entry_metric_values_validate
BEFORE INSERT OR UPDATE ON time_entry_metric_values
FOR EACH ROW EXECUTE FUNCTION enforce_time_entry_metric_value();

-- CMP2-47: a task has at most one optional planned Metric target. Estimates
-- are calculated from estimate_user_id's own history at read time, using either
-- the latest ten valid records or all valid history.
CREATE TABLE IF NOT EXISTS todo_task_metric_targets (
    task_id BIGINT PRIMARY KEY
        REFERENCES todo_tasks(task_id) ON DELETE CASCADE,
    metric_id BIGINT NOT NULL
        REFERENCES metric_definitions(metric_id) ON DELETE RESTRICT,
    target_value NUMERIC(18,4) NOT NULL,
    estimate_user_id BIGINT NOT NULL
        REFERENCES users(user_id) ON DELETE RESTRICT,
    history_mode VARCHAR(10) NOT NULL DEFAULT 'latest_10',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT todo_task_metric_targets_positive CHECK (target_value > 0),
    CONSTRAINT todo_task_metric_targets_history_mode_valid
        CHECK (history_mode IN ('latest_10', 'all'))
);

CREATE INDEX IF NOT EXISTS todo_task_metric_targets_metric_index
    ON todo_task_metric_targets (metric_id, task_id);

DROP TRIGGER IF EXISTS todo_task_metric_targets_set_updated_at
    ON todo_task_metric_targets;
CREATE TRIGGER todo_task_metric_targets_set_updated_at
BEFORE UPDATE ON todo_task_metric_targets
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE OR REPLACE FUNCTION enforce_todo_task_metric_target()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE target_metric_id BIGINT;
        target_estimate_user_id BIGINT;
        metric_user_id BIGINT;
        metric_archived_at TIMESTAMPTZ;
BEGIN
    IF TG_OP = 'DELETE' THEN
        target_metric_id := OLD.metric_id;
        target_estimate_user_id := OLD.estimate_user_id;
    ELSE
        target_metric_id := NEW.metric_id;
        target_estimate_user_id := NEW.estimate_user_id;
    END IF;

    SELECT user_id, archived_at
    INTO metric_user_id, metric_archived_at
    FROM metric_definitions
    WHERE metric_id = target_metric_id;

    IF metric_user_id IS NULL THEN
        RAISE EXCEPTION 'Metric does not exist';
    END IF;

    IF metric_user_id <> target_estimate_user_id THEN
        RAISE EXCEPTION
            'Task estimates must use the Metric owner''s own history';
    END IF;

    IF subscription_tier_at(target_estimate_user_id)
       NOT IN ('trial', 'premium') THEN
        RAISE EXCEPTION
            'An active Trial or Premium subscription is required to change task Metric targets';
    END IF;

    IF TG_OP <> 'DELETE' AND metric_archived_at IS NOT NULL THEN
        RAISE EXCEPTION 'An archived Metric cannot be selected for a task';
    END IF;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS todo_task_metric_targets_validate
    ON todo_task_metric_targets;
CREATE TRIGGER todo_task_metric_targets_validate
BEFORE INSERT OR UPDATE ON todo_task_metric_targets
FOR EACH ROW EXECUTE FUNCTION enforce_todo_task_metric_target();

-- Install this trigger only after every referencing table exists, because the
-- function checks whether deletion would destroy historical meaning.
DROP TRIGGER IF EXISTS metric_definitions_validate_mutation
    ON metric_definitions;
CREATE TRIGGER metric_definitions_validate_mutation
BEFORE INSERT OR UPDATE OR DELETE ON metric_definitions
FOR EACH ROW EXECUTE FUNCTION enforce_metric_definition_mutation();

COMMIT;
