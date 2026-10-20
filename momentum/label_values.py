"""Helpers for managing personal labels on Time Entries."""

ACTIVE_LABEL_TIERS = {"trial", "premium"}

# This correlated expression can be appended to a Time Entry query whose
# Time Entry alias is ``te``.  It keeps label display in the same read as the
# timeline rather than issuing a query per entry.
ENTRY_LABEL_VALUES_SQL = """
(
    SELECT COALESCE(
        jsonb_agg(
            jsonb_build_object('label_id', l.label_id, 'name', l.name)
            ORDER BY LOWER(l.name), l.label_id
        ),
        '[]'::jsonb
    )
    FROM time_entry_labels AS tel
    INNER JOIN labels AS l ON l.label_id = tel.label_id
    WHERE tel.time_entry_id = te.time_entry_id
)
"""


def label_values_from_row(row, index=8):
    """Read label data appended to a Time Entry result row safely."""
    if len(row) <= index or not isinstance(row[index], list):
        return []
    return [
        {"label_id": item.get("label_id"), "name": item.get("name", "Label")}
        for item in row[index]
        if isinstance(item, dict)
    ]


def label_form_state(connection, user_id, entry_id=None):
    """Return current access and labels available for one Time Entry form.

    Saved labels are returned even after a subscription expires so historical
    classification remains visible.  Only active subscribers receive the
    selectable label list.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT
                subscription_tier_at(%s),
                COALESCE(
                    (
                        SELECT jsonb_agg(
                            jsonb_build_object(
                                'label_id', l.label_id,
                                'name', l.name,
                                'selected', FALSE
                            )
                            ORDER BY LOWER(l.name), l.label_id
                        )
                        FROM labels AS l
                        WHERE l.user_id = %s
                    ),
                    '[]'::jsonb
                ),
                COALESCE(
                    (
                        SELECT jsonb_agg(
                            jsonb_build_object(
                                'label_id', l.label_id,
                                'name', l.name,
                                'selected', TRUE
                            )
                            ORDER BY LOWER(l.name), l.label_id
                        )
                        FROM time_entry_labels AS tel
                        INNER JOIN labels AS l ON l.label_id = tel.label_id
                        INNER JOIN time_entries AS te
                            ON te.time_entry_id = tel.time_entry_id
                        WHERE tel.time_entry_id = %s AND te.user_id = %s
                    ),
                    '[]'::jsonb
                )
            """,
            (user_id, user_id, entry_id, user_id),
        )
        row = cursor.fetchone()

    if not isinstance(row, (tuple, list)) or not row:
        return False, []
    has_access = str(row[0]).lower() in ACTIVE_LABEL_TIERS
    available = row[1] if len(row) > 1 and isinstance(row[1], list) else []
    saved = row[2] if len(row) > 2 and isinstance(row[2], list) else []
    selected_ids = {
        int(item["label_id"])
        for item in saved
        if isinstance(item, dict) and item.get("label_id") is not None
    }
    labels = available if has_access else saved
    return has_access, [
        {
            "label_id": int(item["label_id"]),
            "name": item.get("name", "Label"),
            "selected": int(item["label_id"]) in selected_ids,
        }
        for item in labels
        if isinstance(item, dict) and item.get("label_id") is not None
    ]


def label_submission_present(form):
    """Return whether a form attempted to add, remove, or replace labels."""
    return (
        bool(form.getlist("label_ids"))
        if hasattr(form, "getlist")
        else bool(form.get("label_ids"))
    )


def prepare_label_inputs(labels, source=None):
    """Validate submitted label IDs against the signed-in user's own labels."""
    inputs = [dict(label) for label in labels]
    if source is None:
        return inputs, [], []

    raw_ids = (
        source.getlist("label_ids")
        if hasattr(source, "getlist")
        else source.get("label_ids", [])
    )
    if isinstance(raw_ids, str):
        raw_ids = [raw_ids]
    errors = []
    if len(raw_ids) != len(set(raw_ids)):
        errors.append("Each label can be applied only once to a Time Entry.")

    available = {str(label["label_id"]): label for label in inputs}
    selected = []
    for raw_id in raw_ids:
        if raw_id not in available:
            errors.append("Choose only labels from your personal label list.")
            continue
        if raw_id not in selected:
            selected.append(raw_id)

    selected_set = set(selected)
    for label in inputs:
        label["selected"] = str(label["label_id"]) in selected_set
    return inputs, [int(label_id) for label_id in selected], errors


def insert_label_assignments(cursor, entry_id, label_ids):
    """Attach validated labels while the Time Entry is being created."""
    for label_id in label_ids:
        cursor.execute(
            """
            INSERT INTO time_entry_labels (time_entry_id, label_id)
            VALUES (%s, %s)
            """,
            (entry_id, label_id),
        )


def sync_label_assignments(cursor, entry_id, label_ids, existing_labels):
    """Replace a Time Entry's labels without touching the Time Entry itself."""
    existing_ids = {
        int(label["label_id"]) for label in existing_labels if label.get("selected")
    }
    selected_ids = set(label_ids)
    for label_id in existing_ids - selected_ids:
        cursor.execute(
            """
            DELETE FROM time_entry_labels
            WHERE time_entry_id = %s AND label_id = %s
            """,
            (entry_id, label_id),
        )
    for label_id in selected_ids - existing_ids:
        cursor.execute(
            """
            INSERT INTO time_entry_labels (time_entry_id, label_id)
            VALUES (%s, %s)
            """,
            (entry_id, label_id),
        )
