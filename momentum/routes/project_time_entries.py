"""Routes for viewing a project's complete time-entry history."""

from flask import Blueprint

from ..auth import login_required
from .projects import render_project_overview

bp = Blueprint("project_time_entries", __name__)


@bp.get("/projects/<int:project_id>/time-entries")
@login_required
def time_entries(project_id):
    """Show all time entries to a current project member."""
    return render_project_overview(project_id, missing_status=404)
