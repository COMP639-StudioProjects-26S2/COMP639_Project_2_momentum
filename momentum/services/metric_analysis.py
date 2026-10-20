"""Metric validation, productivity charts, and statistical duration estimates."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from ..timezones import user_time_zone


def estimate_hours_by_rate(rates, target):
    """Return Decimal best/average/worst hours from nonempty positive rates.

    Callers validate targets and samples for their feature. Both task estimates
    and the personal estimator use this same statistical calculation.
    """
    mean = sum(rates, Decimal("0")) / len(rates)
    return {
        "best": target / max(rates),
        "average": target / mean,
        "worst": target / min(rates),
    }


def _decimal_text(value, decimal_places=None):
    """Format database NUMERIC values consistently for Metric pages."""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return str(value)
    if decimal_places is not None:
        quantum = Decimal("1").scaleb(-decimal_places)
        return format(number.quantize(quantum, rounding=ROUND_HALF_UP), "f")
    rendered = format(number, "f")
    return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered


def _history_date(value):
    """Display a Time Entry date in the signed-in user's timezone."""
    timezone = user_time_zone()
    if getattr(value, "tzinfo", None) is not None:
        value = value.astimezone(timezone)
    return value.strftime("%d %b %Y")


def history_entry_from_row(row, unit):
    """Calculate one live productivity result from a Time Entry row."""
    duration_hours = Decimal(str((row[2] - row[1]).total_seconds())) / Decimal("3600")
    quantity = Decimal(str(row[6]))
    rate = quantity / duration_hours
    return {
        "time_entry_id": row[0],
        "date": _history_date(row[1]),
        "project_id": row[3],
        "project_name": row[4],
        "activity": row[5],
        "quantity": _decimal_text(quantity),
        "duration_hours": _decimal_text(duration_hours, 2),
        "rate": _decimal_text(rate, 2),
        "unit": unit,
        "quantity_decimal": quantity,
        "duration_decimal": duration_hours,
    }


def validate_estimator_form(source):
    """Validate a Metric target and supported history range."""
    values = {
        "metric_id": source.get("metric_id", "").strip(),
        "target_quantity": source.get("target_quantity", "").strip(),
        "history_range": source.get("history_range", "latest10").strip(),
    }
    errors = []
    target_quantity = None

    if not values["metric_id"]:
        errors.append("Select a Metric.")
    else:
        try:
            int(values["metric_id"])
        except ValueError:
            errors.append("Select a valid Metric.")

    if not values["target_quantity"]:
        errors.append("Enter a target quantity.")
    else:
        try:
            target_quantity = Decimal(values["target_quantity"])
        except InvalidOperation:
            errors.append("Enter a valid positive target quantity.")
        else:
            if not target_quantity.is_finite() or target_quantity <= 0:
                errors.append("Target quantity must be greater than zero.")

    if values["history_range"] not in {"latest10", "all"}:
        errors.append("Select a valid history range.")

    return values, target_quantity, errors


def _duration_display(hours):
    """Render an estimated decimal-hour duration in useful clock units."""
    minutes = max(
        1,
        int((hours * Decimal("60")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
    )
    whole_hours, remaining_minutes = divmod(minutes, 60)
    if whole_hours and remaining_minutes:
        return f"{whole_hours} hr {remaining_minutes} min"
    if whole_hours:
        return f"{whole_hours} hr"
    return f"{remaining_minutes} min"


def calculate_duration_estimates(rows, target_quantity):
    """Estimate Decimal target quantity from (quantity, start, end) history rows.

    Return best/average/worst estimate dictionaries, a single estimate for one
    usable sample, or an empty list for no positive-duration positive-quantity
    samples. Each result includes raw Decimal hours and display strings.
    """
    rates = []
    for row in rows:
        duration_hours = Decimal(str((row[2] - row[1]).total_seconds())) / Decimal(
            "3600"
        )
        quantity = Decimal(str(row[0]))
        if duration_hours > 0 and quantity > 0:
            rates.append(quantity / duration_hours)

    if not rates:
        return []

    bounds = estimate_hours_by_rate(rates, target_quantity)
    cases = (
        (("Estimate", "single", "average"),)
        if len(rates) == 1
        else (
            ("Best", "best", "best"),
            ("Average", "average", "average"),
            ("Worst", "worst", "worst"),
        )
    )
    return [
        {
            "label": label,
            "tone": tone,
            "hours": bounds[case],
            "hours_text": _decimal_text(bounds[case], 2),
            "duration_text": _duration_display(bounds[case]),
        }
        for label, tone, case in cases
    ]


def build_estimate_result(history_rows, target_quantity, history_range):
    """Create one shared result used by the estimator and task insight."""
    estimates = calculate_duration_estimates(history_rows, target_quantity)
    return {
        "estimates": estimates,
        "chart": build_productivity_chart(history_rows),
        "sample_count": len(history_rows),
        "range_label": (
            "Latest 10 records"
            if history_range == "latest10"
            else "All available history"
        ),
        "target_quantity": _decimal_text(target_quantity),
        "insufficient": not estimates,
        "single_sample": len(estimates) == 1,
    }


def build_anonymised_insight_summary(result, history_rows, *, due_date=None):
    """Return only the statistics that the external AI service may receive."""
    rates = []
    for quantity, started_at, ended_at in reversed(history_rows):
        duration_hours = Decimal(
            str((ended_at - started_at).total_seconds())
        ) / Decimal("3600")
        if duration_hours > 0 and Decimal(str(quantity)) > 0:
            rates.append(_decimal_text(Decimal(str(quantity)) / duration_hours, 2))

    # Construct a statistics-only object instead of passing database rows or
    # Metric metadata to the external AI provider.
    summary = {
        "target_quantity": result["target_quantity"],
        "history_scope": result["range_label"],
        "sample_count": result["sample_count"],
        "historical_rates_per_hour_oldest_to_newest": rates,
        "official_estimates": [
            {
                "case": estimate["label"],
                "hours": estimate["hours_text"],
                "display": estimate["duration_text"],
            }
            for estimate in result["estimates"]
        ],
    }
    if due_date is not None:
        summary["task_due_date"] = due_date.isoformat()
    return summary


def build_productivity_chart(rows):
    """Build restrained SVG chart coordinates from valid historical rates."""
    history = []
    for row in reversed(rows):
        duration_hours = Decimal(str((row[2] - row[1]).total_seconds())) / Decimal(
            "3600"
        )
        quantity = Decimal(str(row[0]))
        if duration_hours <= 0 or quantity <= 0:
            continue
        rate = quantity / duration_hours
        history.append(
            {
                "date": _history_date(row[1]),
                "rate": rate,
                "rate_text": _decimal_text(rate, 2),
            }
        )

    if not history:
        return None

    rates = [item["rate"] for item in history]
    minimum = min(rates)
    maximum = max(rates)
    span = maximum - minimum
    left, right, top, bottom = (
        Decimal("90"),
        Decimal("860"),
        Decimal("34"),
        Decimal("235"),
    )

    for index, item in enumerate(history):
        if len(history) == 1:
            x_value = (left + right) / 2
        else:
            x_value = left + (right - left) * Decimal(index) / Decimal(len(history) - 1)
        # Equal rates have no vertical range; centre the line rather than divide
        # by zero while scaling chart coordinates.
        if span == 0:
            y_value = (top + bottom) / 2
        else:
            y_value = bottom - (item["rate"] - minimum) / span * (bottom - top)
        item["x"] = _decimal_text(x_value, 2)
        item["y"] = _decimal_text(y_value, 2)

    if span == 0:
        guides = [
            {
                "y": _decimal_text((top + bottom) / 2, 2),
                "rate": _decimal_text(maximum, 2),
            }
        ]
    else:
        middle = (minimum + maximum) / 2
        guides = [
            {"y": _decimal_text(top, 2), "rate": _decimal_text(maximum, 2)},
            {
                "y": _decimal_text((top + bottom) / 2, 2),
                "rate": _decimal_text(middle, 2),
            },
            {"y": _decimal_text(bottom, 2), "rate": _decimal_text(minimum, 2)},
        ]

    polyline = " ".join(f"{item['x']},{item['y']}" for item in history)
    area = (
        f"{history[0]['x']},{_decimal_text(bottom, 2)} "
        f"{polyline} "
        f"{history[-1]['x']},{_decimal_text(bottom, 2)}"
    )
    return {
        "points": history,
        "polyline": polyline,
        "area": area,
        "guides": guides,
        "first_date": history[0]["date"],
        "last_date": history[-1]["date"],
    }


def validate_metric_form(source):
    """Return normalized Metric fields and clear validation errors."""
    values = {
        "name": source.get("name", "").strip(),
        "unit": source.get("unit", "").strip(),
        "description": source.get("description", "").strip(),
    }
    errors = []

    if not values["name"]:
        errors.append("Metric name is required.")
    elif len(values["name"]) > 100:
        errors.append("Metric name must be 100 characters or fewer.")

    if not values["unit"]:
        errors.append("Unit is required.")
    elif len(values["unit"]) > 40:
        errors.append("Unit must be 40 characters or fewer.")

    if len(values["description"]) > 1000:
        errors.append("Description must be 1,000 characters or fewer.")

    return values, errors


def metric_from_row(row):
    """Convert the shared Metric query row into presentation fields."""
    return {
        "metric_id": row[0],
        "name": row[1],
        "unit": row[2],
        "description": row[3],
        "archived_at": row[4],
        "is_used": row[5],
    }
