"""CMP2-15 member achievement catalogue and progress view."""

from decimal import Decimal

from flask import Blueprint, redirect, render_template, request, session, url_for

from ..achievements import ACHIEVEMENT_METRICS
from ..db import get_db
from ..streaks import fetch_streak_summary

bp = Blueprint("achievement_catalogue", __name__, url_prefix="/achievements")


def _number(value):
    """Render whole numeric values without a decimal suffix."""
    value = Decimal(value or 0)
    return int(value) if value == value.to_integral_value() else value.normalize()


def catalogue_item(row):
    """Convert a joined definition/progress row into presentation data."""
    target = Decimal(row[6] or 0)
    progress = Decimal(row[9] or 0)
    unlocked_at = row[10]
    is_unlocked = unlocked_at is not None
    percentage = 100 if is_unlocked else 0
    if target > 0 and not is_unlocked:
        percentage = min(100, int((progress / target) * 100))

    return {
        "achievement_id": row[0],
        "code": row[1],
        "name": row[2],
        "description": row[3],
        "icon_path": row[4],
        "trigger_type": row[5],
        "requirement": ACHIEVEMENT_METRICS.get(
            row[5], row[5].replace("_", " ").title()
        ),
        "target_value": _number(target),
        "points": row[7],
        "is_active": row[8],
        "progress_value": _number(progress),
        "unlocked_at": unlocked_at,
        "is_unlocked": is_unlocked,
        "progress_percentage": percentage,
        "status": "earned"
        if is_unlocked
        else ("in_progress" if progress > 0 else "locked"),
    }


@bp.get("")
@bp.get("/")
def catalogue():
    """Show active achievements or preserved awards for an expired account."""
    user_id = session.get("user_id")
    if user_id is None:
        return redirect(url_for("auth.login", next=request.path))

    connection = get_db()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT subscription_tier_at(u.user_id),
                   (us.trial_used OR us.period_ends_at IS NOT NULL) AS had_access
            FROM users AS u
            LEFT JOIN user_subscriptions AS us ON us.user_id = u.user_id
            WHERE u.user_id = %s
            """,
            (user_id,),
        )
        subscription_row = cursor.fetchone()
        tier = subscription_row[0] if subscription_row else "free"
        had_access = bool(subscription_row and subscription_row[1])
        has_active_access = tier in {"trial", "premium"}

        streaks = (
            fetch_streak_summary(cursor, user_id)
            if has_active_access
            else {"current": 0, "longest": 0}
        )

        cursor.execute(
            """
            SELECT ad.achievement_id, ad.code, ad.name, ad.description,
                   ad.icon_path, ad.trigger_type, ad.target_value, ad.points,
                   ad.is_active, COALESCE(ua.progress_value, 0), ua.unlocked_at
            FROM achievement_definitions AS ad
            LEFT JOIN user_achievements AS ua
              ON ua.achievement_id = ad.achievement_id
             AND ua.user_id = %s
            WHERE (ad.is_active OR ua.unlocked_at IS NOT NULL)
              AND (%s OR ua.unlocked_at IS NOT NULL)
            ORDER BY
                (ua.unlocked_at IS NOT NULL) DESC,
                ua.unlocked_at DESC NULLS LAST,
                CASE WHEN COALESCE(ua.progress_value, 0) > 0 THEN 0 ELSE 1 END,
                LOWER(ad.name), ad.achievement_id
            """,
            (user_id, has_active_access),
        )
        achievements = [catalogue_item(row) for row in cursor.fetchall()]

    earned = [item for item in achievements if item["is_unlocked"]]
    available = [item for item in achievements if not item["is_unlocked"]]
    total_points = sum(item["points"] for item in earned)
    active_total = sum(1 for item in achievements if item["is_active"])
    active_earned = sum(1 for item in earned if item["is_active"])
    completion_percentage = (
        int((active_earned / active_total) * 100) if active_total else 0
    )

    if earned:
        session["recent_achievement"] = {
            "name": earned[0]["name"],
            "icon_path": earned[0]["icon_path"],
        }

    return render_template(
        "achievements/catalogue.html",
        achievements=achievements,
        earned=earned,
        available=available,
        total_points=total_points,
        completion_percentage=completion_percentage,
        has_active_access=has_active_access,
        had_access=had_access,
        subscription_tier=tier,
        streaks=streaks,
    )
