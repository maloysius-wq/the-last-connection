"""Preserve bounded runtime evidence across a restart, without uploading it."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from ai_bridge.session_export import RUNTIME_FILES, runtime_log_tails

LOG = logging.getLogger("tlc.runtime")


def begin_launch(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    boundaries = directory / "launch-boundaries.json"
    offsets = {name: (directory / name).stat().st_size
               if (directory / name).is_file() else 0
               for name in RUNTIME_FILES if name.endswith(".log")}
    previous = directory / "previous-launch"
    try:
        if previous.is_symlink():
            raise OSError("Previous-launch folder is a symbolic link")
        previous.mkdir(exist_ok=True)
        # Only the immediate prior launch, never the whole historical log.
        # The first upgraded launch has no reliable old boundary.
        prior = json.loads(boundaries.read_text(encoding="utf-8")) if boundaries.is_file() else {}
        valid = (isinstance(prior, dict) and all(
            type(prior.get(name)) is int and 0 <= prior[name] <= offsets[name]
            for name in offsets))
        snapshot = runtime_log_tails(directory, prior) if valid else {}
        for name in RUNTIME_FILES:
            path = previous / name
            if path.exists() or path.is_symlink():
                path.unlink()
            if name in snapshot:
                path.write_bytes(snapshot[name])
    except (OSError, ValueError, TypeError):
        LOG.exception("Could not retain previous runtime diagnostics")
    try:
        temp = boundaries.with_suffix(".tmp")
        temp.write_text(json.dumps(offsets), encoding="utf-8")
        temp.replace(boundaries)
    except OSError:
        LOG.exception("Could not write runtime log boundaries")
    return offsets
