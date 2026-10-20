"""Shared session authentication for protected HTTP endpoints."""

from functools import wraps

from flask import redirect, request, session, url_for


def login_required(view):
    """Redirect anonymous requests to login, preserving the requested path.

    Args:
        view: The Flask view to protect.

    Returns:
        A wrapped view that accepts the original positional and keyword arguments.
    """

    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if session.get("user_id") is None:
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)

    return wrapped_view
