"""Own and recover the local inference child; never retry player turns."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import threading

LOG = logging.getLogger("tlc.runtime")


def exit_status(code):
    if code is None:
        return None
    return {"code": code, "hex": "0x%08X" % (code & 0xffffffff)}


def stop_child(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=8)


class ModelSupervisor:
    """Restart only an exited owned process, at most twice per game launch."""
    def __init__(self, process, acceleration, starter, status_path, initial,
                 max_restarts=2):
        self.process = process
        self.starter = starter
        self.status_path = Path(status_path)
        self.max_restarts = max_restarts
        self.lock = threading.RLock()
        self.state = dict(initial, acceleration=acceleration,
                          gpu_active=acceleration.startswith(("vulkan","inkwell-cuda")),
                          dialogue_state="ready", restarts=0, events=[])
        self._record("model_ready", pid=getattr(process, "pid", None))

    def _record(self, event, **fields):
        entry = {"utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                 "event": event, **fields}
        with self.lock:
            self.state["events"] = (self.state["events"] + [entry])[-32:]
            try:
                temp = self.status_path.with_suffix(".tmp")
                temp.write_text(json.dumps(self.state, indent=2), encoding="utf-8")
                temp.replace(self.status_path)
            except OSError:
                LOG.exception("Could not write runtime status")
        LOG.info("%s %s", event, fields)

    def status(self):
        with self.lock:
            state = self.state["dialogue_state"]
            if state == "ready" and self.process.poll() is not None:
                state = "restarting"
            return {"state": state, "restarts": self.state["restarts"],
                    "acceleration": self.state["acceleration"],
                    **{key: self.state[key] for key in ("model_filename", "dialogue_profile", "dialogue_runtime", "inkwell_experimental", "gpu_active") if key in self.state}}

    def tick(self, game):
        if game.poll() is not None:
            return
        with self.lock:
            if self.state["dialogue_state"] != "ready":
                return
            code = self.process.poll()
            if code is None:
                return
            self.state["dialogue_state"] = "restarting"
        self._record("model_exited", exit_status=exit_status(code))
        while game.poll() is None and self.state["restarts"] < self.max_restarts:
            with self.lock:
                self.state["restarts"] += 1
            self._record("model_restart_started", attempt=self.state["restarts"])
            try:
                process, mode, failures = self.starter(lambda: game.poll() is not None)
                with self.lock:
                    self.process = process
                    self.state.update(acceleration=mode, gpu_active=mode.startswith(("vulkan","inkwell-cuda")),
                                      dialogue_state="ready", failed_attempts=failures)
                self._record("model_recovered", pid=getattr(process, "pid", None), acceleration=mode)
                return
            except Exception as exc:
                LOG.exception("Model restart attempt failed")
                self._record("model_restart_failed", reason=type(exc).__name__)
        with self.lock:
            self.state["dialogue_state"] = "unavailable"
        self._record("model_recovery_exhausted")

    def close(self):
        with self.lock:
            process = self.process
            self.state["dialogue_state"] = "stopped"
        stop_child(process)
        self._record("model_stopped", exit_status=exit_status(process.poll()))

    def game_exited(self, code):
        self._record("game_exited", exit_status=exit_status(code))
