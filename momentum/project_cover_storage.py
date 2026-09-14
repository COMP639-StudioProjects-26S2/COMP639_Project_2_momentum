"""Storage helpers used when deleting project cover images."""

from pathlib import Path

from flask import current_app


def project_cover_directory():
    """Return the directory used to store project cover images."""
    configured_directory = current_app.config.get(
        "PROJECT_COVER_IMAGE_UPLOAD_DIR"
    )

    if configured_directory:
        return Path(configured_directory)

    # This fallback matches the storage location used by SCRUM-45 / PR #25.
    return Path(current_app.instance_path) / "project_cover_images"


def remove_project_cover_file(filename):
    """Safely remove a stored project cover file if it exists."""
    if not filename:
        return

    # The database should contain only a filename, never another directory.
    if Path(filename).name != filename:
        current_app.logger.warning(
            "Unsafe project cover filename was not removed: %s",
            filename,
        )
        return

    try:
        (project_cover_directory() / filename).unlink()
    except FileNotFoundError:
        # The file may already have been removed; deletion can still continue.
        pass
    except OSError:
        current_app.logger.warning(
            "Could not remove project cover image: %s",
            filename,
        )