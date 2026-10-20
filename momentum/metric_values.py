"""Helpers for attaching personal Metrics to Time Entries."""

from decimal import Decimal, InvalidOperation

ACTIVE_SUBSCRIPTION_TIERS = {"trial", "premium"}

# This correlated expression can be appended to any query whose Time Entry
# alias is ``te``. Keeping it in the original query avoids extra cursor reads
# and keeps existing timeline/project queries efficient.
ENTRY_METRIC_VALUES_SQL = """
(
    SELECT COALESCE(
        jsonb_agg(
            jsonb_build_object(
                'metric_id', md.metric_id,
                'name', md.name,
                'unit', md.unit,
                'value', temv.value
            )
            ORDER BY LOWER(md.name), md.metric_id
        ),
        '[]'::jsonb
    )
    FROM time_entry_metric_values AS temv
    INNER JOIN metric_definitions AS md ON md.metric_id = temv.metric_id
    WHERE temv.time_entry_id = te.time_entry_id
)
"""


def _plain_number(value):
    """Return a human-friendly decimal value without scientific notation."""
    try:
        rendered = format(Decimal(str(value)), "f")
    except (InvalidOperation, TypeError, ValueError):
        return str(value)
    return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered


def metric_values_from_row(row, index=7):
    """Safely read the JSON Metric collection appended to an entry row."""
    if len(row) <= index or not isinstance(row[index], list):
        return []
    return [
        {
            "metric_id": item.get("metric_id"),
            "name": item.get("name", "Metric"),
            "unit": item.get("unit", ""),
            "value": _plain_number(item.get("value", "")),
        }
        for item in row[index]
        if isinstance(item, dict)
    ]


def metric_form_state(connection, user_id, entry_id=None):
    """Load the user's selectable Metrics and values saved on one entry."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT
                subscription_tier_at(%s),
                COALESCE(
                    (
                        SELECT jsonb_agg(
                            jsonb_build_object(
                                'metric_id', md.metric_id,
                                'name', md.name,
                                'unit', md.unit,
                                'description', md.description,
                                'archived', FALSE,
                                'value', NULL
                            )
                            ORDER BY LOWER(md.name), md.metric_id
                        )
                        FROM metric_definitions AS md
                        WHERE md.user_id = %s AND md.archived_at IS NULL
                    ),
                    '[]'::jsonb
                ),
                COALESCE(
                    (
                        SELECT jsonb_agg(
                            jsonb_build_object(
                                'metric_id', md.metric_id,
                                'name', md.name,
                                'unit', md.unit,
                                'description', md.description,
                                'archived', (md.archived_at IS NOT NULL),
                                'value', temv.value
                            )
                            ORDER BY LOWER(md.name), md.metric_id
                        )
                        FROM time_entry_metric_values AS temv
                        INNER JOIN metric_definitions AS md
                            ON md.metric_id = temv.metric_id
                        INNER JOIN time_entries AS te
                            ON te.time_entry_id = temv.time_entry_id
                        WHERE temv.time_entry_id = %s AND te.user_id = %s
                    ),
                    '[]'::jsonb
                )
            """,
            (user_id, user_id, entry_id, user_id),
        )
        row = cursor.fetchone()

    if not isinstance(row, (tuple, list)) or not row:
        return False, []

    has_access = str(row[0]).lower() in ACTIVE_SUBSCRIPTION_TIERS
    active = row[1] if len(row) > 1 and isinstance(row[1], list) else []
    saved = row[2] if len(row) > 2 and isinstance(row[2], list) else []
    merged = {}

    # Active definitions are selectable only while entitled. Previously saved
    # values are always merged back so archived Metrics remain visible and can
    # still be removed from historical entries.
    if has_access:
        for item in active:
            if isinstance(item, dict) and item.get("metric_id") is not None:
                merged[int(item["metric_id"])] = dict(item)
    for item in saved:
        if isinstance(item, dict) and item.get("metric_id") is not None:
            merged[int(item["metric_id"])] = dict(item)

    metrics = []
    for metric_id in sorted(
        merged,
        key=lambda value: (str(merged[value].get("name", "")).lower(), value),
    ):
        item = merged[metric_id]
        metrics.append(
            {
                "metric_id": metric_id,
                "name": item.get("name", "Metric"),
                "unit": item.get("unit", ""),
                "description": item.get("description") or "",
                "archived": bool(item.get("archived")),
                "saved_value": (
                    _plain_number(item["value"])
                    if item.get("value") is not None
                    else ""
                ),
            }
        )
    return has_access, metrics


def prepare_metric_inputs(metrics, source=None):
    """Validate selected form Metrics and return redisplay state and values."""
    inputs = [dict(metric) for metric in metrics]
    if source is None:
        for metric in inputs:
            metric["selected"] = bool(metric.get("saved_value"))
            metric["value"] = metric.get("saved_value", "")
        return inputs, [], []

    selected_raw = (
        source.getlist("metric_ids")
        if hasattr(source, "getlist")
        else source.get("metric_ids", [])
    )
    if isinstance(selected_raw, str):
        selected_raw = [selected_raw]
    errors = []
    if len(selected_raw) != len(set(selected_raw)):
        errors.append("Each Metric can be added only once to a Time Entry.")

    available = {str(metric["metric_id"]): metric for metric in inputs}
    selected = []
    for raw_id in selected_raw:
        if raw_id not in available:
            errors.append("Select only one of your active Metrics.")
            continue
        if raw_id not in selected:
            selected.append(raw_id)

    values = []
    for metric in inputs:
        metric_id = str(metric["metric_id"])
        metric["selected"] = metric_id in selected
        metric["value"] = source.get(
            f"metric_value_{metric_id}", metric.get("saved_value", "")
        ).strip()
        if not metric["selected"]:
            continue
        if not metric["value"]:
            errors.append(f"Enter a value for {metric['name']}.")
            continue
        try:
            value = Decimal(metric["value"])
        except (InvalidOperation, TypeError, ValueError):
            errors.append(f"Enter a valid positive number for {metric['name']}.")
            continue
        if not value.is_finite() or value <= 0:
            errors.append(f"{metric['name']} must be greater than zero.")
            continue
        values.append({"metric_id": metric["metric_id"], "value": value})

    return inputs, values, errors


def insert_metric_values(cursor, entry_id, metric_values):
    """Insert validated Metric values for a newly created Time Entry."""
    for item in metric_values:
        cursor.execute(
            """
            INSERT INTO time_entry_metric_values
                (time_entry_id, metric_id, value)
            VALUES (%s, %s, %s)
            """,
            (entry_id, item["metric_id"], item["value"]),
        )


def sync_metric_values(cursor, entry_id, metric_values, existing_metrics):
    """Update, insert, or remove values while preserving one DB transaction."""
    existing_ids = {
        int(metric["metric_id"])
        for metric in existing_metrics
        if metric.get("saved_value")
    }
    selected_ids = {int(item["metric_id"]) for item in metric_values}

    # Apply the set difference with the parent Time Entry update so a failed
    # validation cannot leave its Metric values partially changed.
    for metric_id in existing_ids - selected_ids:
        cursor.execute(
            """
            DELETE FROM time_entry_metric_values
            WHERE time_entry_id = %s AND metric_id = %s
            """,
            (entry_id, metric_id),
        )

    for item in metric_values:
        metric_id = int(item["metric_id"])
        if metric_id in existing_ids:
            cursor.execute(
                """
                UPDATE time_entry_metric_values
                SET value = %s, updated_at = CURRENT_TIMESTAMP
                WHERE time_entry_id = %s AND metric_id = %s
                """,
                (item["value"], entry_id, metric_id),
            )
        else:
            cursor.execute(
                """
                INSERT INTO time_entry_metric_values
                    (time_entry_id, metric_id, value)
                VALUES (%s, %s, %s)
                """,
                (entry_id, metric_id, item["value"]),
            )
