from pathlib import Path
from tempfile import TemporaryDirectory
from io import BytesIO
from unittest.mock import patch
import hashlib
import json
import unittest

from portable import runtime, model_upgrade
from portable.launcher import warm_inkling, find_gguf_candidates

BODY = b"GGUF" + b"model"*20

class Response:
    def __init__(self, data, status=200, headers=None):
        self.data = BytesIO(data)
        self.status = status
        self.headers = headers or {"Content-Length":str(len(data))}
    def geturl(self):
        return "https://example.invalid/weights"
    def read(self, n):
        return self.data.read(n)
    def __enter__(self):
        return self
    def __exit__(self,*args):
        return False

class InstallerTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.models = self.base/"models"
        self.models.mkdir()
        self.model = self.models/runtime.INKLING_MODEL_FILENAME
        self.part = self.models/(runtime.INKLING_MODEL_FILENAME+".part")
        for key,val in (("INKLING_MIN_BYTES",4),("INKLING_MAX_BYTES",1000),
                        ("INKLING_MODEL_SHA256",hashlib.sha256(BODY).hexdigest())):
            p=patch.object(runtime,key,val)
            p.start()
            self.addCleanup(p.stop)
        p=patch("portable.runtime.shutil.disk_usage")
        fs=p.start()
        self.addCleanup(p.stop)
        fs.return_value.free=10_000_000_000

    def test_verified_download(self):
        self.assertEqual(runtime.download_inkling_model(self.base,opener=lambda *a,**k:Response(BODY)),self.model.resolve())
        self.assertEqual(self.model.read_bytes(),BODY)
        self.assertFalse(self.part.exists())

    def test_resume_download(self):
        self.part.write_bytes(BODY[:3])
        def open_range(req,timeout):
            self.assertEqual(req.get_header("Range"),"bytes=3-")
            return Response(BODY[3:],206,{"Content-Range":f"bytes 3-{len(BODY)-1}/{len(BODY)}"})
        runtime.download_inkling_model(self.base,opener=open_range)
        self.assertEqual(self.model.read_bytes(),BODY)

    def test_hash_failure_never_activates(self):
        with self.assertRaises(runtime.RuntimeSetupError):
            runtime.download_inkling_model(self.base,opener=lambda *a,**k:Response(b"GGUFwrong"))
        self.assertFalse(self.model.exists())
        self.assertTrue(self.part.exists())

    def test_cancel_retains_prior_config(self):
        cfg={"model_path":"old.gguf","dialogue_profile":"nov23_exact"}
        runtime_path=self.base/"runtime/inkling/vulkan/llama-server.exe"
        runtime_path.parent.mkdir(parents=True)
        runtime_path.touch()
        result=model_upgrade.choose_upgrade(self.base,cfg,choose=lambda _: "inkling",install=lambda _:None)
        self.assertEqual(result,cfg)

    def test_profile_transition_and_restore_preserve_settings(self):
        old={"model_path":"qwen.gguf","dialogue_profile":"nov23_exact","acceleration":"auto"}
        new=model_upgrade.select_verified_inkling(old,self.model)
        self.assertEqual(new["model_path"],old["model_path"])
        self.assertEqual(old["dialogue_profile"],"nov23_exact")
        self.assertEqual(model_upgrade.restore_previous_profile(new)["dialogue_profile"],"nov23_exact")
        cfg=self.base/"config.json"
        model_upgrade.write_config_atomic(cfg,new)
        self.assertEqual(json.loads(cfg.read_text()),new)
        self.model.write_bytes(BODY)
        self.assertNotIn(self.model.resolve(),find_gguf_candidates(self.base))

    def test_inkwell_prerequisite_failure_does_not_download(self):
        from unittest.mock import Mock
        old={"model_path":"qwen.gguf"}
        for name in ("runtime/inkling/vulkan/llama-server.exe","runtime/inkwell-patched/inkwell"):
            p=self.base/name
            p.parent.mkdir(parents=True,exist_ok=True)
            p.touch()
        install=Mock()
        prepare=Mock(side_effect=RuntimeError("WSL unavailable"))
        report=Mock()
        result=model_upgrade.choose_upgrade(self.base,old,choose=lambda _: "inkwell",install=install,
                   prepare_inkwell=prepare,report_error=report)
        self.assertEqual(result,old)
        install.assert_not_called()
        report.assert_called_once()

    def test_wsl_setup_started_does_not_download_or_change_config(self):
        from unittest.mock import Mock
        old={"model_path":"qwen.gguf","dialogue_profile":"nov23_exact"}
        for name in ("runtime/inkling/vulkan/llama-server.exe","runtime/inkwell-patched/inkwell"):
            p=self.base/name
            p.parent.mkdir(parents=True,exist_ok=True)
            p.touch()
        install=Mock()
        result=model_upgrade.choose_upgrade(
            self.base,old,choose=lambda _: "inkwell",install=install,
            prepare_inkwell=lambda *args:None,
        )
        self.assertEqual(result,old)
        install.assert_not_called()

    def test_inkwell_selection_and_rollback(self):
        from portable.launcher import build_dialogue_backend, dialogue_agent_type
        from ai_bridge.inkwell_experiment import InkwellGrammarBackend
        from ai_bridge.neutral_intelligence import NeutralIntelligenceCandidate
        old={"model_path":"qwen.gguf","dialogue_profile":"nov23_exact"}
        for name in ("runtime/inkling/vulkan/llama-server.exe","runtime/inkwell-patched/inkwell"):
            p=self.base/name
            p.parent.mkdir(parents=True,exist_ok=True)
            p.touch()
        result=model_upgrade.choose_upgrade(self.base,old,choose=lambda _: "inkwell",install=lambda _:self.model,
                   prepare_inkwell=lambda *args:("Ubuntu","/mnt/d/game/runtime"))
        self.assertEqual(result["inkling_runtime"],"inkwell")
        self.assertEqual(result["inkwell_distro"],"Ubuntu")
        self.assertEqual(result["model_path"],old["model_path"])
        backend=build_dialogue_backend(result)
        self.assertIsInstance(backend,InkwellGrammarBackend)
        self.assertIs(dialogue_agent_type(backend),NeutralIntelligenceCandidate)
        restored=model_upgrade.restore_previous_profile(result)
        self.assertEqual(restored["dialogue_profile"],"nov23_exact")
        self.assertNotIn("inkwell_distro",restored)
        self.assertNotIn("inkling_runtime",restored)

    def test_gpu_budget_rejects_missing_or_busy_device(self):
        from portable.inkwell_runtime import choose_cache_budget
        self.assertEqual(choose_cache_budget([{"total_mib":6144,"free_mib":5100}]),3584)
        for devices in (None,[],[{"total_mib":6144,"free_mib":4000}],[{"total_mib":4096,"free_mib":4096}]):
            with self.assertRaises(RuntimeError):
                choose_cache_budget(devices)

    def test_structured_combined_probe_rejects_actions(self):
        from types import SimpleNamespace
        backend=SimpleNamespace(original=SimpleNamespace(plan_goals=lambda _:{"kind":"conversation","speech":"Yes","goals":[]}))
        self.assertEqual(warm_inkling(backend)["status"],"ready")
        backend.original.plan_goals=lambda _:{"kind":"conversation","speech":"Yes","goals":[{"action":"take"}]}
        self.assertEqual(warm_inkling(backend)["status"],"failed")

if __name__=="__main__":
    unittest.main()
