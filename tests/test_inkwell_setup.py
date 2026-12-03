from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
import subprocess
import unittest

from portable import inkwell_setup


class InkwellSetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name) / "TheLastConnection"
        self.base.mkdir()

    def test_available_distros_handles_missing_wsl_and_empty_listing(self):
        with patch("portable.inkwell_runtime.subprocess.run",side_effect=FileNotFoundError()):
            self.assertEqual(inkwell_setup.runtime.available_distros(),[])
        empty=SimpleNamespace(returncode=0,stdout=b"Windows Subsystem for Linux has no installed distributions.\n")
        with patch("portable.inkwell_runtime.subprocess.run",return_value=empty):
            self.assertEqual(inkwell_setup.runtime.available_distros(),[])
        listed=SimpleNamespace(returncode=0,stdout="Ubuntu-22.04\nUbuntu-24.04\n".encode("utf-16-le"))
        with patch("portable.inkwell_runtime.subprocess.run",return_value=listed):
            self.assertEqual(inkwell_setup.runtime.available_distros(),["Ubuntu-22.04","Ubuntu-24.04"])

    def test_wsl_install_targets_dedicated_ubuntu_on_game_drive(self):
        exe = self.base / "wsl.exe"
        exe.touch()
        location = inkwell_setup.wsl_install_location(self.base)
        calls = []
        result = inkwell_setup.launch_wsl_install(
            location, wsl_path=exe,
            shell_execute=lambda *args: calls.append(args) or 33,
        )
        self.assertEqual(result, location)
        self.assertEqual(len(calls), 1)
        hwnd, operation, file, params, cwd, show = calls[0]
        self.assertEqual(operation, "runas")
        self.assertEqual(file, str(exe))
        self.assertIn("--install --distribution Ubuntu-22.04", params)
        self.assertIn("--no-launch", params)
        self.assertIn(str(location), params)
        self.assertEqual(cwd, str(location.parent))
        self.assertEqual(show, 1)

    def test_wsl_install_cancelled_uac_does_not_continue(self):
        exe = self.base / "wsl.exe"
        exe.touch()
        with self.assertRaisesRegex(RuntimeError, "approval was cancelled"):
            inkwell_setup.launch_wsl_install(
                self.base / "WSL", wsl_path=exe,
                shell_execute=lambda *args: 1223,
            )

    def test_wsl_install_refuses_nonempty_unregistered_location(self):
        location = self.base / "WSL"
        location.mkdir()
        (location / "important.txt").write_text("keep")
        with self.assertRaisesRegex(RuntimeError, "already contains files"):
            inkwell_setup.launch_wsl_install(
                location, wsl_path=self.base / "missing.exe",
                shell_execute=lambda *args: 33,
            )

    def test_wsl_gpu_snapshot_reads_passthrough_memory(self):
        calls=[]
        def fake_wsl(distro,*args,**kwargs):
            calls.append((distro,args))
            if "test -x" in args[-1]:
                return "yes"
            return "0, 6144, 512, 5632"
        with patch.object(inkwell_setup.runtime,"wsl",side_effect=fake_wsl):
            rows=inkwell_setup.runtime.wsl_gpu_snapshot("Ubuntu-22.04")
        self.assertEqual(rows,[{"index":0,"total_mib":6144,"used_mib":512,"free_mib":5632}])
        self.assertEqual(calls[0][0],"Ubuntu-22.04")
        self.assertIn("/usr/lib/wsl/lib/nvidia-smi",calls[1][1][0])

    def test_wsl_gpu_snapshot_reports_missing_host_driver(self):
        with patch.object(inkwell_setup.runtime,"wsl",side_effect=RuntimeError("not found")):
            with self.assertRaisesRegex(RuntimeError,"Windows NVIDIA driver"):
                inkwell_setup.runtime.wsl_gpu_snapshot("Ubuntu-22.04")

    def test_cuda_scripts_install_runtime_libraries_without_linux_driver(self):
        for version, repo in (("22.04", "ubuntu2204"), ("24.04", "ubuntu2404")):
            script = inkwell_setup.cuda_install_script(version)
            self.assertIn(repo, script)
            self.assertIn("cuda-libraries-12-6", script)
            self.assertNotIn("cuda-drivers", script)
            self.assertNotIn("apt-get install -y cuda-12-6", script)
            self.assertIn("/usr/lib/wsl/lib/nvidia-smi", script)
        with self.assertRaisesRegex(RuntimeError, "supports Ubuntu 22.04 or 24.04"):
            inkwell_setup.cuda_install_script("20.04")

    def test_install_cuda_uses_root_only_inside_selected_distro(self):
        commands = []
        def fake_wsl(*args, **kwargs):
            return "22.04"
        def runner(command, **kwargs):
            commands.append((command, kwargs))
            return SimpleNamespace(returncode=0, stdout="installed", stderr="")
        with patch.object(inkwell_setup.runtime, "wsl", side_effect=fake_wsl), \
             patch.object(inkwell_setup, "cuda_libraries_ready", return_value=True):
            self.assertTrue(inkwell_setup.install_cuda_libraries(
                "Ubuntu-22.04", runner=runner
            ))
        command, kwargs = commands[0]
        self.assertEqual(command[:5], [
            "wsl.exe", "--distribution", "Ubuntu-22.04", "--user", "root"
        ])
        self.assertIn("cuda-libraries-12-6", command[-1])
        self.assertNotIn("cuda-drivers", command[-1])
        self.assertEqual(kwargs["timeout"], 1800)

    def test_no_distro_waits_for_registration_then_continues_setup(self):
        with patch.object(inkwell_setup.runtime, "verify_bundle", return_value=self.base), \
             patch.object(inkwell_setup.runtime, "available_distros", return_value=[]), \
             patch.object(inkwell_setup, "launch_wsl_install") as install, \
             patch("tkinter.messagebox.askyesno", return_value=True), \
             patch.object(inkwell_setup, "_wait_for_ubuntu_dialog", return_value=True) as wait, \
             patch.object(inkwell_setup.runtime, "wsl_gpu_snapshot", return_value=[{"index":0,"total_mib":6144,"used_mib":500,"free_mib":5644}]), \
             patch.object(inkwell_setup, "cuda_libraries_ready", return_value=True), \
             patch.object(inkwell_setup.runtime, "preflight", return_value="/mnt/d/game/runtime"):
            result = inkwell_setup.prepare_inkwell(self.base)
        self.assertEqual(result, ("Ubuntu-22.04", "/mnt/d/game/runtime"))
        install.assert_called_once()
        self.assertIn("WSL-Ubuntu2204", str(install.call_args.args[0]))
        wait.assert_called_once_with("Ubuntu-22.04", wait_for_registration=True)

    def test_no_distro_cancel_does_not_start_install(self):
        with patch.object(inkwell_setup.runtime, "verify_bundle", return_value=self.base), \
             patch.object(inkwell_setup.runtime, "available_distros", return_value=[]), \
             patch.object(inkwell_setup, "launch_wsl_install") as install, \
             patch("tkinter.messagebox.askyesno", return_value=False):
            self.assertIsNone(inkwell_setup.prepare_inkwell(self.base))
        install.assert_not_called()

    def test_cold_start_waits_and_continues_without_opening_terminal(self):
        with patch.object(inkwell_setup, "distro_initialized", side_effect=[False, True]) as probe, \
             patch.object(inkwell_setup, "open_distro_first_run") as launch:
            self.assertTrue(inkwell_setup.wait_for_ubuntu("Ubuntu-22.04", retry_wait=lambda _: None))
        self.assertEqual(probe.call_count, 2)
        launch.assert_not_called()

    def test_first_run_opens_terminal_once_and_waits_until_ready(self):
        with patch.object(inkwell_setup, "distro_initialized", side_effect=[False, False, False, False, True]) as probe, \
             patch.object(inkwell_setup, "open_distro_first_run") as launch:
            self.assertTrue(inkwell_setup.wait_for_ubuntu("Ubuntu-22.04", retry_wait=lambda _: None))
        self.assertEqual(probe.call_count, 5)
        launch.assert_called_once_with("Ubuntu-22.04")

    def test_waits_for_registration_before_probing(self):
        with patch.object(inkwell_setup.runtime, "available_distros", side_effect=[[], [], ["Ubuntu-22.04"]]) as listed, \
             patch.object(inkwell_setup, "distro_initialized", return_value=True) as probe:
            self.assertTrue(inkwell_setup.wait_for_ubuntu("Ubuntu-22.04",
                wait_for_registration=True, retry_wait=lambda _: None))
        self.assertEqual(listed.call_count, 3)
        probe.assert_called_once_with("Ubuntu-22.04")

    def test_cancel_wait_keeps_model_unchanged(self):
        with patch.object(inkwell_setup.runtime, "verify_bundle", return_value=self.base), \
             patch.object(inkwell_setup.runtime, "available_distros", return_value=["Ubuntu-22.04"]), \
             patch.object(inkwell_setup, "_wait_for_ubuntu_dialog", return_value=False), \
             patch.object(inkwell_setup.runtime, "wsl_gpu_snapshot") as gpu:
            self.assertIsNone(inkwell_setup.prepare_inkwell(self.base))
        gpu.assert_not_called()

    def test_cancel_polling_stops_without_opening_terminal(self):
        cancelled = Mock(side_effect=[False, True])
        with patch.object(inkwell_setup, "distro_initialized", return_value=False), \
             patch.object(inkwell_setup, "open_distro_first_run") as launch:
            self.assertFalse(inkwell_setup.wait_for_ubuntu("Ubuntu-22.04",
                cancelled=cancelled, retry_wait=lambda _: None))
        launch.assert_not_called()

    def test_cuda_libraries_are_installed_only_after_consent(self):
        with patch.object(inkwell_setup.runtime, "verify_bundle", return_value=self.base), \
             patch.object(inkwell_setup.runtime, "available_distros", return_value=["Ubuntu-22.04"]), \
             patch.object(inkwell_setup, "_wait_for_ubuntu_dialog", return_value=True), \
             patch.object(inkwell_setup.runtime, "wsl_gpu_snapshot", return_value=[{"index":0,"total_mib":6144,"used_mib":500,"free_mib":5644}]), \
             patch.object(inkwell_setup, "cuda_libraries_ready", return_value=False), \
             patch.object(inkwell_setup, "_install_progress_dialog") as install, \
             patch.object(inkwell_setup.runtime, "preflight", return_value="/mnt/d/game/runtime"), \
             patch("tkinter.messagebox.askyesno", return_value=True):
            result = inkwell_setup.prepare_inkwell(self.base)
        self.assertEqual(result, ("Ubuntu-22.04", "/mnt/d/game/runtime"))
        install.assert_called_once_with("Ubuntu-22.04")

    def test_insufficient_vram_stops_before_cuda_or_model_download(self):
        with patch.object(inkwell_setup.runtime, "verify_bundle", return_value=self.base), \
             patch.object(inkwell_setup.runtime, "available_distros", return_value=["Ubuntu-22.04"]), \
             patch.object(inkwell_setup, "_wait_for_ubuntu_dialog", return_value=True), \
             patch.object(inkwell_setup.runtime, "wsl_gpu_snapshot", return_value=[{"index":0,"total_mib":6144,"used_mib":2048,"free_mib":4096}]), \
             patch.object(inkwell_setup, "cuda_libraries_ready") as libraries, \
             patch.object(inkwell_setup.runtime, "preflight") as preflight, \
             patch.object(inkwell_setup, "_install_progress_dialog") as install:
            with self.assertRaisesRegex(RuntimeError, "Not enough free NVIDIA GPU memory"):
                inkwell_setup.prepare_inkwell(self.base)
        libraries.assert_not_called()
        preflight.assert_not_called()
        install.assert_not_called()

    def test_declining_cuda_libraries_keeps_existing_configuration(self):
        with patch.object(inkwell_setup.runtime, "verify_bundle", return_value=self.base), \
             patch.object(inkwell_setup.runtime, "available_distros", return_value=["Ubuntu-22.04"]), \
             patch.object(inkwell_setup, "_wait_for_ubuntu_dialog", return_value=True), \
             patch.object(inkwell_setup.runtime, "wsl_gpu_snapshot", return_value=[{"index":0,"total_mib":6144,"used_mib":500,"free_mib":5644}]), \
             patch.object(inkwell_setup, "cuda_libraries_ready", return_value=False), \
             patch.object(inkwell_setup, "_install_progress_dialog") as install, \
             patch("tkinter.messagebox.askyesno", return_value=False):
            self.assertIsNone(inkwell_setup.prepare_inkwell(self.base))
        install.assert_not_called()


if __name__ == "__main__":
    unittest.main()
