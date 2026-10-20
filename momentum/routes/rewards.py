"""CMP2-62 member coin shop and owned profile borders."""

import secrets

from flask import (
    Blueprint,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from ..auth import login_required
from ..db import get_db
from ..repositories.profiles import fetch_profile
from ..rewards import (
    BORDERS,
    STREAK_MILESTONES,
    award_streak_coins,
    equip_border,
    purchase_border,
)
from ..streaks import fetch_streak_summary
from ..subscription_state import has_premium_access

bp = Blueprint("rewards", __name__, url_prefix="/rewards")


def has_reward_access(connection, user_id):
    """Check effective access in SQL rather than trusting stale session state."""
    with connection.cursor() as cursor:
        return has_premium_access(cursor, user_id)


def premium_redirect():
    flash("The reward shop is available with Trial and Premium plans.", "info")
    return redirect(url_for("subscription_plans.plans"))


@bp.get("/")
@login_required
def shop():
    connection = get_db()
    user_id = session["user_id"]
    if not has_reward_access(connection, user_id):
        return premium_redirect()
    with connection.cursor() as cursor:
        profile = fetch_profile(cursor, user_id)
    if profile is None:
        abort(404)
    award_streak_coins(connection, user_id)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT balance, equipped_border FROM reward_wallets WHERE user_id = %s",
            (user_id,),
        )
        balance, equipped = cursor.fetchone()
        cursor.execute(
            "SELECT border_key FROM owned_profile_borders WHERE user_id = %s",
            (user_id,),
        )
        owned = {row[0] for row in cursor.fetchall()}
        streaks = fetch_streak_summary(cursor, user_id)
        cursor.execute(
            """SELECT amount, description, created_at AT TIME ZONE %s
               FROM coin_transactions WHERE user_id = %s
               ORDER BY transaction_id DESC LIMIT 20 OFFSET %s""",
            (profile["timezone"], user_id, history_page() * 20),
        )
        history = cursor.fetchall()
        cursor.execute(
            "SELECT COUNT(*) FROM coin_transactions WHERE user_id = %s", (user_id,)
        )
        total = cursor.fetchone()[0]
    connection.commit()
    session["profile_border"] = equipped if equipped in BORDERS else "default"
    session.setdefault("reward_csrf", secrets.token_urlsafe(32))
    return render_template(
        "rewards/shop.html",
        profile=profile,
        balance=balance,
        equipped=equipped,
        owned=owned,
        borders=BORDERS,
        milestones=STREAK_MILESTONES,
        streaks=streaks,
        history=history,
        page=history_page(),
        has_next=(history_page() + 1) * 20 < total,
    )


def history_page():
    try:
        return max(0, min(int(request.args.get("page", 0)), 1000000))
    except (ValueError, TypeError):
        return 0


@bp.post("/<action>")
@login_required
def change_reward(action):
    if action not in {"purchase", "equip"}:
        abort(404)
    token = request.form.get("csrf_token", "")
    if not token or not secrets.compare_digest(token, session.get("reward_csrf", "")):
        abort(403)
    connection = get_db()
    if not has_reward_access(connection, session["user_id"]):
        return premium_redirect()
    key = request.form.get("border_key", "")
    with connection.cursor() as cursor:
        error = (purchase_border if action == "purchase" else equip_border)(
            cursor, session["user_id"], key
        )
    if error:
        connection.rollback()
        flash(error, "warning")
    else:
        connection.commit()
        if action == "equip":
            session["profile_border"] = key
        flash(
            "Border purchased. You can now equip it."
            if action == "purchase"
            else "Profile border updated.",
            "success",
        )
    return redirect(url_for("rewards.shop"))
