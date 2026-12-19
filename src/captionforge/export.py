"""Publish only fully written files, never replacing an existing destination."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from .document import Document
from .timeline import CaptionError


def publish_new(path: Path, payload: bytes) -> None:
    """Stage beside the output. Unsupported filesystems fail closed."""
    temporary = tempfile.NamedTemporaryFile(
        mode="wb", prefix=".captionforge-", dir=path.parent, delete=False
    )
    staged = Path(temporary.name)
    try:
        with temporary:
            temporary.write(payload)
            temporary.flush()
            os.fsync(temporary.fileno())
        # Both operations reject existing paths atomically. POSIX rename()
        # would replace the destination; a hard link is intentional here.
        if os.name == "nt":
            os.rename(staged, path)
        else:
            os.link(staged, path)
    except FileExistsError as exc:
        raise CaptionError(f"refusing to overwrite {path}") from exc
    finally:
        staged.unlink(missing_ok=True)


def save(document: Document, path: Path | str) -> None:
    """Export to a new file of the same format as the source document."""
    destination = Path(path)
    if destination.suffix.lower() != "." + document.kind:
        raise CaptionError(
            f"output must end in .{document.kind}; format conversion is not supported"
        )
    publish_new(destination, document.source.encode("utf-8"))
