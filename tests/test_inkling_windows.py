"""Experimental Inkling profile is isolated from the shipped Qwen path."""
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
import unittest
from portable import runtime, launcher
from ai_bridge.inkling_experiment import InklingNeutralBackend
from ai_bridge.neutral_intelligence import NeutralIntelligenceCandidate
from ai_bridge.neutral_scene import NeutralSceneBackend, NeutralSceneCandidate

class Process:
    returncode = None
    def poll(self):
        return self.returncode

class InklingWindowsTests(unittest.TestCase):
    def setUp(self):
        self.folder=TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.base=Path(self.folder.name)
        for family in ("llama","inkling"):
            for mode in ("cpu","vulkan"):
                path=self.base/"runtime"/family/mode/"llama-server.exe"
                path.parent.mkdir(parents=True)
                path.write_bytes(b"MZ")
        self.models=self.base/"models"
        self.models.mkdir()
        self.inkling=self.models/runtime.INKLING_MODEL_FILENAME
        self.inkling.write_bytes(b"GGUFdummy")
        self.config={"dialogue_profile":runtime.INKLING_PROFILE,"model_path":"original-qwen.gguf"}

    def test_profile_selects_exact_tested_agent_and_transport(self):
        backend=launcher.build_dialogue_backend(self.config)
        self.assertIsInstance(backend,InklingNeutralBackend)
        self.assertIs(launcher.dialogue_agent_type(backend),NeutralIntelligenceCandidate)
        old=launcher.build_dialogue_backend({})
        self.assertIs(type(old),NeutralSceneBackend)
        self.assertIs(launcher.dialogue_agent_type(old),NeutralSceneCandidate)

    def test_warmup_reports_underlying_transport_failure_without_waiving_probe(self):
        backend = Mock()
        try:
            try:
                raise ValueError("Server did not acknowledge native TLC grammar")
            except ValueError as exc:
                raise RuntimeError("Inkwell response rejected") from exc
        except RuntimeError as exc:
            backend.original.plan_goals.side_effect = exc
        result = launcher.warm_inkling(backend)
        self.assertEqual(result["status"], "failed")
        self.assertIn("did not acknowledge", result["cause"])

    def test_probe_records_disconnect_and_process_exit(self):
        backend = Mock()
        backend.original.plan_goals.side_effect = OSError("Remote end closed connection without response")
        proc = Process()
        proc.returncode = 101
        log = StringIO()
        with patch.object(launcher, "gpu_memory_snapshot", return_value=[{"free_mib":512}]):
            report = launcher.run_inkling_probe(backend, proc, log, "before voice initialization")
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["process_exit_code"], 101)
        self.assertEqual(report["gpu_before"], [{"free_mib":512}])
        self.assertIn("Remote end closed connection", log.getvalue())
        with self.assertRaisesRegex(launcher.PortableSetupError, "before voice initialization"):
            launcher.require_inkling_probe(report)

    def test_probe_does_not_accept_response_from_exited_engine(self):
        backend = Mock()
        backend.original.plan_goals.return_value = {"kind":"conversation", "goals":[], "speech":"Yes."}
        proc = Process()
        proc.returncode = 1
        with patch.object(launcher, "gpu_memory_snapshot", return_value=[]):
            report = launcher.run_inkling_probe(backend, proc, StringIO(), "with voice initialized")
        self.assertEqual(report["status"], "failed")
        with self.assertRaises(launcher.PortableSetupError):
            launcher.require_inkling_probe(report)

    def test_probe_preserves_success_and_voice_validation(self):
        backend = Mock()
        backend.original.plan_goals.return_value = {"kind":"conversation", "goals":[], "speech":"Yes."}
        with patch.object(launcher, "gpu_memory_snapshot", return_value=[]):
            report = launcher.run_inkling_probe(backend, Process(), StringIO(), "with voice initialized")
        self.assertEqual(report["status"], "ready")
        launcher.require_inkling_probe(report)

    def test_does_not_replace_qwen_path(self):
        self.assertEqual(launcher.select_inkling_model(self.base,self.config),self.inkling.resolve())
        self.assertEqual(self.config["model_path"],"original-qwen.gguf")
        self.inkling.unlink()
        with self.assertRaises(launcher.PortableSetupError):
            launcher.select_inkling_model(self.base,self.config)

    def test_inkling_never_uses_qwen_runtime_or_implicit_cpu(self):
        choices=runtime.runtime_candidates(self.base,inkling=True)
        self.assertEqual([c[0] for c in choices],["vulkan-inkling","vulkan-inkling-partial"])
        self.assertTrue(all("inkling" in c[1].parts for c in choices))
        self.assertEqual(runtime.runtime_candidates(self.base,"cpu",inkling=True)[0][0],"cpu-inkling")
        (self.base/"runtime/inkling/vulkan/llama-server.exe").unlink()
        with self.assertRaises(runtime.RuntimeSetupError):
            runtime.runtime_candidates(self.base,inkling=True)

    def test_moe_offload_and_template_flags(self):
        commands=[]
        def popen(cmd,**kwargs):
            commands.append(cmd)
            return Process()
        _,mode,_=runtime.start_model_server(self.base,self.inkling,self.config,StringIO(),
                   ready=lambda _:True,popen=popen,sleep=lambda _:None)
        self.assertEqual(mode,"vulkan-inkling")
        cmd=commands[0]
        self.assertIn("--cpu-moe",cmd)
        self.assertEqual(cmd[cmd.index("--fit-target")+1],"2048")
        self.assertIn('{"reasoning_effort":"none"}',cmd)
        self.assertIn(str(self.inkling),cmd)
        self.assertNotIn("original-qwen.gguf",cmd)

if __name__=="__main__":
    unittest.main()
