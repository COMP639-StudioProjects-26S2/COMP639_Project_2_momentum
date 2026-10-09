-- CMP2-53: personal labels that paid users can attach to their time entries.
-- Run after sql/003_premium_feature.sql so subscription_tier_at() exists.
BEGIN;

CREATE TABLE IF NOT EXISTS labels (
    label_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    name VARCHAR(80) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT labels_name_not_blank CHECK (btrim(name) <> '')
);

CREATE UNIQUE INDEX IF NOT EXISTS labels_user_name_ci_unique
    ON labels (user_id, LOWER(btrim(name)));
CREATE INDEX IF NOT EXISTS labels_user_name_index
    ON labels (user_id, LOWER(name), label_id);

DROP TRIGGER IF EXISTS labels_set_updated_at ON labels;
CREATE TRIGGER labels_set_updated_at
BEFORE UPDATE ON labels
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE IF NOT EXISTS time_entry_labels (
    time_entry_id BIGINT NOT NULL
        REFERENCES time_entries(time_entry_id) ON DELETE CASCADE,
    label_id BIGINT NOT NULL
        REFERENCES labels(label_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (time_entry_id, label_id)
);

CREATE INDEX IF NOT EXISTS time_entry_labels_label_entry_index
    ON time_entry_labels (label_id, time_entry_id);

CREATE OR REPLACE FUNCTION enforce_label_definition_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    owner_id BIGINT;
BEGIN
    owner_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.user_id ELSE NEW.user_id END;

    IF TG_OP = 'UPDATE' AND NEW.user_id IS DISTINCT FROM OLD.user_id THEN
        RAISE EXCEPTION 'A label cannot be transferred to another user';
    END IF;

    IF subscription_tier_at(owner_id) NOT IN ('trial', 'premium') THEN
        RAISE EXCEPTION
            'An active Trial or Premium subscription is required to manage labels';
    END IF;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS labels_validate_mutation ON labels;
CREATE TRIGGER labels_validate_mutation
BEFORE INSERT OR UPDATE OR DELETE ON labels
FOR EACH ROW EXECUTE FUNCTION enforce_label_definition_mutation();

CREATE OR REPLACE FUNCTION enforce_time_entry_label()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    entry_user_id BIGINT;
    label_user_id BIGINT;
BEGIN
    SELECT user_id INTO entry_user_id
    FROM time_entries
    WHERE time_entry_id = NEW.time_entry_id;

    SELECT user_id INTO label_user_id
    FROM labels
    WHERE label_id = NEW.label_id;

    IF entry_user_id IS NULL OR label_user_id IS NULL THEN
        RAISE EXCEPTION 'The time entry or label does not exist';
    END IF;

    IF entry_user_id <> label_user_id THEN
        RAISE EXCEPTION
            'A user can apply only their own labels to their own time entries';
    END IF;

    IF subscription_tier_at(entry_user_id) NOT IN ('trial', 'premium') THEN
        RAISE EXCEPTION
            'An active Trial or Premium subscription is required to apply labels';
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS time_entry_labels_validate ON time_entry_labels;
CREATE TRIGGER time_entry_labels_validate
BEFORE INSERT OR UPDATE ON time_entry_labels
FOR EACH ROW EXECUTE FUNCTION enforce_time_entry_label();

COMMIT;
