"""Shared CMP2-46/47 calculations and user-owned metric persistence."""

from decimal import Decimal, InvalidOperation
from flask import abort, session


def positive_value(raw):
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        raise ValueError("Enter a positive number with at most four decimal places.")
    if (
        not value.is_finite()
        or value <= 0
        or value >= Decimal("100000000000000")
        or value.as_tuple().exponent < -4
    ):
        raise ValueError("Enter a positive number with at most four decimal places.")
    return value


def require_metric_access(cursor, user_id):
    cursor.execute("SELECT subscription_tier_at(%s)", (user_id,))
    row = cursor.fetchone()
    if not row or row[0] not in {"trial", "premium"}:
        abort(403)


def active_metrics(cursor, user_id):
    cursor.execute(
        "SELECT metric_id, name, unit FROM metric_definitions WHERE user_id = %s AND archived_at IS NULL ORDER BY LOWER(name), metric_id",
        (user_id,),
    )
    return [dict(metric_id=x[0], name=x[1], unit=x[2]) for x in cursor.fetchall()]


def own_metric(cursor, user_id, metric_id):
    try:
        metric_id = int(metric_id)
    except (TypeError, ValueError):
        raise ValueError("Select one of your active Metrics.")
    cursor.execute(
        "SELECT name, unit FROM metric_definitions WHERE metric_id = %s AND user_id = %s AND archived_at IS NULL FOR SHARE",
        (metric_id, user_id),
    )
    if not cursor.fetchone():
        raise ValueError("Select one of your active Metrics.")
    return metric_id


def calculate_estimates(rates, target):
    target = positive_value(target)
    rates = [Decimal(str(x)) for x in rates]
    rates = [x for x in rates if x.is_finite() and x > 0]
    if not rates:
        return dict(
            count=0,
            message="Insufficient history: record a valid actual Metric value first.",
        )
    mean = sum(rates) / len(rates)
    return dict(
        count=len(rates),
        best=target / max(rates),
        average=target / mean,
        worst=target / min(rates),
        message=(
            "Single-sample estimate"
            if len(rates) == 1
            else "Best / Average / Worst estimates"
        ),
    )


def estimate(cursor, user_id, metric_id, target, history_mode="latest_10"):
    if history_mode not in {"latest_10", "all"}:
        raise ValueError("Select latest 10 or all history.")
    cursor.execute(
        """
        SELECT mv.value / (EXTRACT(EPOCH FROM (te.end_timestamp-te.start_timestamp))/3600)
        FROM time_entry_metric_values mv
        JOIN metric_definitions md ON md.metric_id=mv.metric_id
        JOIN time_entries te ON te.time_entry_id=mv.time_entry_id
        WHERE mv.metric_id=%s AND md.user_id=%s AND te.user_id=%s
          AND te.end_timestamp IS NOT NULL AND te.end_timestamp>te.start_timestamp
          AND mv.value>0
          AND NOT EXISTS (SELECT 1 FROM time_entries other WHERE other.user_id=te.user_id
              AND other.time_entry_id<>te.time_entry_id
              AND other.start_timestamp<te.end_timestamp AND other.end_timestamp>te.start_timestamp)
        ORDER BY te.end_timestamp DESC, te.time_entry_id DESC
    """ + (" LIMIT 10" if history_mode == "latest_10" else ""),
        (metric_id, user_id, user_id),
    )
    result = calculate_estimates([x[0] for x in cursor.fetchall()], target)
    result["history_mode"] = history_mode
    return result


def task_target(cursor, task_id):
    cursor.execute(
        """SELECT t.metric_id,t.target_value,t.estimate_user_id,t.history_mode,m.name,m.unit,u.username
        FROM todo_task_metric_targets t JOIN metric_definitions m ON m.metric_id=t.metric_id
        JOIN users u ON u.user_id=t.estimate_user_id WHERE t.task_id=%s""",
        (task_id,),
    )
    x = cursor.fetchone()
    return (
        dict(
            zip(
                (
                    "metric_id",
                    "target_value",
                    "estimate_user_id",
                    "history_mode",
                    "name",
                    "unit",
                    "username",
                ),
                x,
            )
        )
        if x
        else None
    )


def save_task_target(cursor, task_id, source):
    action = source.get("metric_action", "keep")
    if action == "keep":
        return
    if action not in {"set", "clear"}:
        raise ValueError("Select a valid Metric action.")
    actor = session["user_id"]
    require_metric_access(cursor, actor)
    if action == "clear":
        cursor.execute(
            "DELETE FROM todo_task_metric_targets WHERE task_id=%s", (task_id,)
        )
        return
    metric_id = own_metric(cursor, actor, source.get("metric_id"))
    value = positive_value(source.get("metric_target"))
    mode = source.get("history_mode", "latest_10")
    if mode not in {"latest_10", "all"}:
        raise ValueError("Select latest 10 or all history.")
    cursor.execute(
        """INSERT INTO todo_task_metric_targets(task_id,metric_id,target_value,estimate_user_id,history_mode)
      VALUES (%s,%s,%s,%s,%s) ON CONFLICT(task_id) DO UPDATE SET metric_id=EXCLUDED.metric_id,
      target_value=EXCLUDED.target_value,estimate_user_id=EXCLUDED.estimate_user_id,history_mode=EXCLUDED.history_mode""",
        (task_id, metric_id, value, actor, mode),
    )


def save_actual(cursor, entry_id, source):
    raw = source.get("actual_metric_value", "").strip()
    if not raw:
        return
    actor = session["user_id"]
    require_metric_access(cursor, actor)
    metric_id = own_metric(cursor, actor, source.get("actual_metric_id"))
    value = positive_value(raw)
    cursor.execute(
        "INSERT INTO time_entry_metric_values(time_entry_id,metric_id,value) VALUES (%s,%s,%s)",
        (entry_id, metric_id, value),
    )
