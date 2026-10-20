"""Image signatures and private storage for profiles and project covers."""

from pathlib import Path

from flask import current_app


def image_directory(kind):
    """Return the configured profile/project_cover directory, with a local default."""
    if kind not in {"profile", "project_cover"}:
        raise ValueError("Unknown image category")
    configured = current_app.config.get(f"{kind.upper()}_IMAGE_UPLOAD_DIR")
    return (
        Path(configured)
        if configured
        else Path(current_app.instance_path) / f"{kind}_images"
    )


def remove_stored_image(filename, kind):
    """Best-effort deletion of a stored filename within its private directory.

    Reject path components from database values. Missing files are harmless;
    filesystem errors are logged without masking the caller's database result.
    """
    if not filename or Path(filename).name != filename:
        return
    try:
        (image_directory(kind) / filename).unlink()
    except FileNotFoundError:
        pass
    except OSError:
        current_app.logger.warning("Could not remove %s image %s", kind, filename)


def detect_image_extension(data):
    """Return a server-controlled extension for JPEG/PNG/WebP bytes, or None.

    The filename and browser MIME type are deliberately ignored. Size limits,
    storage paths, and transaction cleanup remain with the upload caller.
    """
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None
