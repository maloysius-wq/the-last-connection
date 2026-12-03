"""Runtime supervisor and bounded diagnostic export regression tests."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
import io
import json
import unittest
import zipfile

from portable.supervisor import ModelSupervisor
from portable.diagnostics import begin_launch
from ai_bridge.agent import SessionStore
from ai_bridge.session_export import build_session_archive
from ai_bridge.voice import resolve_voice_engine


class Process:
    def __init__(self, code=None):
        self.code = code
        self.pid = 123
    def poll(self):
        return self.code
    def terminate(self):
        self.code = 1
    def wait(self, timeout=None):
        return self.code


class RuntimeResilience(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "runtime-status.json"

    def test_exited_model_restarts_without_replaying_requests(self):
        original = Process(0xc0000005)
        replacement = Process()
        start = Mock(return_value=(replacement, "vulkan", []))
        supervisor = ModelSupervisor(original, "vulkan", start, self.path, {})
        self.assertEqual(supervisor.status()["state"], "restarting")
        supervisor.tick(Process())
        self.assertIs(supervisor.process, replacement)
        self.assertEqual(supervisor.status()["state"], "ready")
        state = json.loads(self.path.read_text())
        self.assertEqual(state["restarts"], 1)
        event = next(x for x in state["events"] if x["event"] == "model_exited")
        self.assertEqual(event["exit_status"]["hex"], "0xC0000005")
        supervisor.tick(Process())
        start.assert_called_once()
        supervisor.close()
        self.assertEqual(replacement.poll(), 1)

    def test_status_reports_initialized_model_not_requested_selection(self):
        supervisor = ModelSupervisor(Process(), "inkwell-cuda-wsl", Mock(), self.path,
            {"model_filename":"Inkling.gguf", "inkwell_experimental":True, "dialogue_profile":"inkwell_grammar_experiment"})
        status = supervisor.status()
        self.assertEqual(status["model_filename"], "Inkling.gguf")
        self.assertTrue(status["inkwell_experimental"])
        self.assertTrue(status["gpu_active"])
        self.assertEqual(status["state"], "ready")

    def test_repeated_recovery_is_bounded_and_game_stays_open(self):
        start = Mock(side_effect=OSError("cannot start"))
        supervisor = ModelSupervisor(Process(1), "vulkan", start, self.path, {})
        game = Process()
        supervisor.tick(game)
        self.assertEqual(start.call_count, 2)
        self.assertEqual(supervisor.status()["state"], "unavailable")
        self.assertIsNone(game.poll())
        supervisor.tick(game)
        self.assertEqual(start.call_count, 2)

    def test_no_recovery_when_game_has_closed(self):
        start = Mock()
        supervisor = ModelSupervisor(Process(1), "vulkan", start, self.path, {})
        supervisor.tick(Process(0))
        start.assert_not_called()

    def test_diagnostics_include_only_current_launch_and_known_names(self):
        logs = self.root / "logs"
        logs.mkdir()
        old = b"previous launch private\n"
        (logs / "llama-server.log").write_bytes(old + b"new launch failed\n")
        (logs / "runtime-status.json").write_text('{"dialogue_state":"unavailable"}')
        (logs / "unrelated-secret.txt").write_text("not exported")
        store = SessionStore(self.root / "sessions")
        archive = build_session_archive(store, "eli_test", "Hello", {},
            log_directory=logs, log_offsets={"llama-server.log": len(old)})
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            self.assertEqual(z.read("runtime/llama-server.log"), b"new launch failed\n")
            self.assertNotIn("runtime/unrelated-secret.txt", z.namelist())
            self.assertIn("runtime/runtime-status.json", z.namelist())

    def test_restart_retains_immediate_prior_launch_failure_for_export(self):
        logs = self.root / "logs"
        logs.mkdir()
        path = logs / "launcher.log"
        path.write_bytes(b"ancient private launch\n")
        begin_launch(logs)
        with path.open("ab") as output:
            output.write(b"failed launch evidence\n")
        (logs / "runtime-status.json").write_text('{"dialogue_state":"unavailable"}')
        offsets = begin_launch(logs)
        with path.open("ab") as output:
            output.write(b"restarted launch\n")
        store = SessionStore(self.root / "sessions")
        raw = build_session_archive(store, "eli_test", "hello", {},
                                    log_directory=logs, log_offsets=offsets)
        with zipfile.ZipFile(io.BytesIO(raw)) as zipped:
            self.assertEqual(zipped.read("runtime/previous/launcher.log"), b"failed launch evidence\n")
            self.assertEqual(zipped.read("runtime/launcher.log"), b"restarted launch\n")
            self.assertIn("runtime/previous/runtime-status.json", zipped.namelist())

    def test_auto_policy_is_shared_and_explicit_cpu_is_preserved(self):
        available = {"nano_cuda_ready": True, "nano_ready": True, "piper_ready": True}
        self.assertEqual(resolve_voice_engine("auto", available), "nano_cuda")
        self.assertEqual(resolve_voice_engine("nano_cpu", available), "nano_cpu")
        self.assertEqual(resolve_voice_engine("auto", dict(available, nano_cuda_ready=False)), "nano_cpu")
