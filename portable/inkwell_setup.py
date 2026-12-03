"""First-run, consent-based WSL2/CUDA setup for the experimental Inkwell backend.

Installs a dedicated Ubuntu distribution beside the portable game on the same
drive. Windows feature changes require UAC and may require a reboot. CUDA
runtime libraries are installed inside Ubuntu only; the Windows NVIDIA driver
is passed through by WSL and must never be replaced by a Linux driver.
"""
from pathlib import Path
import os
import queue
import subprocess
import threading
import time

from portable import inkwell_runtime as runtime

DISTRO = "Ubuntu-22.04"


def wsl_install_location(base):
    base = Path(base).resolve()
    return base.parent / (base.name + "-WSL-Ubuntu2204")


def launch_wsl_install(location, *, shell_execute=None, wsl_path=None):
    """Request UAC and launch Microsoft's WSL2 + Ubuntu installation."""
    location = Path(location).resolve()
    if location.exists() and (not location.is_dir() or any(location.iterdir())):
        raise RuntimeError(
            "The WSL installation folder already contains files but Ubuntu is not registered. "
            "Nothing was overwritten. Choose another game folder or inspect: " + str(location)
        )
    if shell_execute is None:
        import ctypes
        shell_execute = ctypes.windll.shell32.ShellExecuteW
        shell_execute.argtypes = [
            ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
            ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int,
        ]
        shell_execute.restype = ctypes.c_void_p
    if wsl_path is None:
        windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
        wsl_path = windir / "System32" / "wsl.exe"
    if not Path(wsl_path).is_file():
        raise RuntimeError("Windows Subsystem for Linux (wsl.exe) is not available on this Windows installation.")
    location.parent.mkdir(parents=True, exist_ok=True)
    params = f'--install --distribution {DISTRO} --location "{location}" --no-launch'
    result = shell_execute(None, "runas", str(wsl_path), params, str(location.parent), 1)
    result = int(result or 0)
    if result == 1223:
        raise RuntimeError("Windows administrator approval was cancelled. No WSL changes were made.")
    if result <= 32:
        raise RuntimeError(f"Windows could not start WSL setup (ShellExecute code {result}).")
    return location


def distro_initialized(distro, *, runner=subprocess.run):
    try:
        result = runner(
            ["wsl.exe", "--distribution", distro, "--exec", "/bin/true"],
            capture_output=True, timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def open_distro_first_run(distro, *, popen=subprocess.Popen):
    """Open the distro visibly so its one-time Linux user creation is interactive."""
    return popen(
        ["wsl.exe", "--distribution", distro],
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
    )


def wait_for_ubuntu(distro, *, wait_for_registration=False, cancelled=lambda: False,
                    progress=lambda message: None, retry_wait=time.sleep):
    """Keep the selected setup alive through cold starts and Linux account creation.

    A failed readiness probe is not proof of unfinished setup. Each individual
    probe has a timeout; the overall wait ends only on readiness or cancellation.
    Never start more than one interactive Ubuntu terminal automatically.
    """
    registered = not wait_for_registration
    failures = 0
    terminal_opened = False
    while not cancelled():
        if not registered:
            progress("Waiting for Windows to register " + distro +
                     ". Follow any Windows setup prompts; restart only if Windows requires it.")
            registered = distro in runtime.available_distros()
            if not registered:
                retry_wait(2)
                continue
        progress("Waiting for " + distro + " to respond. Setup will resume automatically.")
        if distro_initialized(distro):
            return not cancelled()
        if cancelled():
            return False
        failures += 1
        if failures >= 2 and not terminal_opened:
            try:
                open_distro_first_run(distro)
                terminal_opened = True
            except OSError:
                # The distribution may still be initializing; keep probing.
                pass
        if terminal_opened:
            progress("Ubuntu is still starting. If its terminal asks for a Linux username "
                     "and password, complete that setup. You do not need to restart the game.")
        retry_wait(2)
    return False


def _wait_for_ubuntu_dialog(distro, *, wait_for_registration=False):
    import tkinter as tk
    from tkinter import ttk
    root = tk.Tk()
    root.title("The Last Connection | Waiting for Ubuntu")
    root.geometry("560x235")
    root.resizable(False, False)
    ttk.Label(root, text="Preparing Ubuntu for Inkwell", font=("Segoe UI", 14, "bold")).pack(pady=(18, 8))
    detail = tk.StringVar(value="Checking Ubuntu readiness. Setup continues automatically.")
    ttk.Label(root, textvariable=detail, wraplength=510, justify="center").pack(padx=20, pady=6)
    bar = ttk.Progressbar(root, length=480, mode="indeterminate")
    bar.pack(pady=10)
    bar.start(12)
    events = queue.Queue()
    cancelled = threading.Event()
    result = [False]
    def cancel():
        cancelled.set()
        button.configure(state="disabled")
        detail.set("Cancelling the readiness check. Installed files and models will be preserved.")
    button = ttk.Button(root, text="Cancel and use previous model", command=cancel)
    button.pack(pady=5)
    root.protocol("WM_DELETE_WINDOW", cancel)
    def worker():
        try:
            ready = wait_for_ubuntu(distro, wait_for_registration=wait_for_registration,
                cancelled=cancelled.is_set, retry_wait=cancelled.wait,
                progress=lambda message: events.put(("progress", message)))
            events.put(("done", ready))
        except Exception as exc:
            events.put(("error", exc))
    def poll():
        try:
            while True:
                event, value = events.get_nowait()
                if event == "progress":
                    if not cancelled.is_set():
                        detail.set(value)
                else:
                    result[0] = value
                    bar.stop()
                    root.destroy()
                    return
        except queue.Empty:
            pass
        root.after(150, poll)
    threading.Thread(target=worker, daemon=True).start()
    root.after(150, poll)
    root.mainloop()
    if cancelled.is_set():
        return False
    if isinstance(result[0], Exception):
        raise result[0]
    return result[0] is True


def cuda_libraries_ready(distro, *, run=runtime.wsl):
    script = (
        "ldconfig -p 2>/dev/null | grep -q 'libcudart.so.12' && "
        "ldconfig -p 2>/dev/null | grep -q 'libcublas.so.12' && "
        "ldconfig -p 2>/dev/null | grep -q 'libcublasLt.so.12'"
    )
    try:
        run(distro, "bash", "-lc", script, timeout=15)
        return True
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return False


def cuda_install_script(ubuntu_version):
    repositories = {"22.04": "ubuntu2204", "24.04": "ubuntu2404"}
    repo = repositories.get(ubuntu_version)
    if repo is None:
        raise RuntimeError(
            "Automatic CUDA setup supports Ubuntu 22.04 or 24.04. "
            "Install the dedicated Ubuntu 22.04 distribution with the game's setup option."
        )
    keyring = f"https://developer.download.nvidia.com/compute/cuda/repos/{repo}/x86_64/cuda-keyring_1.1-1_all.deb"
    return f"""set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
if ldconfig -p 2>/dev/null | grep -q 'libcudart.so.12' && ldconfig -p 2>/dev/null | grep -q 'libcublas.so.12' && ldconfig -p 2>/dev/null | grep -q 'libcublasLt.so.12'; then
  echo 'CUDA 12 runtime libraries already installed.'
else
  apt-get update
  apt-get install -y --no-install-recommends ca-certificates wget
  wget -q '{keyring}' -O /tmp/cuda-keyring_1.1-1_all.deb
  dpkg -i /tmp/cuda-keyring_1.1-1_all.deb
  apt-get update
  # This meta-package installs CUDA runtime libraries only. It does not
  # install Linux NVIDIA display/kernel drivers. WSL supplies libcuda from Windows.
  apt-get install -y --no-install-recommends cuda-libraries-12-6
  ldconfig
fi
ldconfig -p | grep -q 'libcudart.so.12'
ldconfig -p | grep -q 'libcublas.so.12'
ldconfig -p | grep -q 'libcublasLt.so.12'
test -x /usr/lib/wsl/lib/nvidia-smi
/usr/lib/wsl/lib/nvidia-smi -L
"""


def install_cuda_libraries(distro, *, runner=subprocess.run, progress=None):
    version = runtime.wsl(
        distro, "bash", "-lc", ". /etc/os-release && printf %s \"$VERSION_ID\"", timeout=15
    )
    script = cuda_install_script(version)
    if progress:
        progress("Installing NVIDIA CUDA 12.6 runtime libraries inside Ubuntu...")
    command = [
        "wsl.exe", "--distribution", distro, "--user", "root",
        "--exec", "bash", "-lc", script,
    ]
    try:
        result = runner(
            command, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=1800, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("CUDA library installation timed out. Reopen the game and retry; apt can safely resume.") from exc
    except OSError as exc:
        raise RuntimeError("Could not start the Ubuntu CUDA library installer: " + str(exc)) from exc
    output = (result.stdout or "") + "\n" + (result.stderr or "")
    if result.returncode:
        tail = "\n".join(output.splitlines()[-14:])
        raise RuntimeError("CUDA runtime library installation failed:\n" + tail)
    if not cuda_libraries_ready(distro):
        raise RuntimeError("The installer finished, but CUDA 12 runtime libraries could not be verified.")
    if progress:
        progress("CUDA runtime libraries installed and verified.")
    return True


def _install_progress_dialog(distro):
    import tkinter as tk
    from tkinter import ttk
    root = tk.Tk()
    root.title("The Last Connection | CUDA setup")
    root.geometry("500x190")
    root.resizable(False, False)
    ttk.Label(root, text="Preparing Inkwell's CUDA runtime", font=("Segoe UI", 13, "bold")).pack(pady=(22, 10))
    detail = tk.StringVar(value="Installing CUDA 12.6 runtime libraries in Ubuntu. This can take several minutes.")
    ttk.Label(root, textvariable=detail, wraplength=440, justify="center").pack(padx=24, pady=8)
    bar = ttk.Progressbar(root, length=420, mode="indeterminate")
    bar.pack(pady=14)
    bar.start(12)
    events = queue.Queue()
    result = [None]
    def worker():
        try:
            install_cuda_libraries(distro, progress=lambda value: events.put(("progress", value)))
            events.put(("done", True))
        except Exception as exc:
            events.put(("error", str(exc)))
    def poll():
        try:
            while True:
                event, value = events.get_nowait()
                if event == "progress":
                    detail.set(value)
                elif event == "done":
                    result[0] = True
                    bar.stop()
                    root.destroy()
                    return
                elif event == "error":
                    result[0] = value
                    bar.stop()
                    root.destroy()
                    return
        except queue.Empty:
            pass
        root.after(150, poll)
    root.protocol("WM_DELETE_WINDOW", lambda: None)
    threading.Thread(target=worker, daemon=True).start()
    root.after(150, poll)
    root.mainloop()
    if result[0] is not True:
        raise RuntimeError(result[0] or "CUDA setup was interrupted.")


def prepare_inkwell(base, preferred=None):
    """Prepare an isolated Ubuntu+CUDA runtime, returning (distro, runtime path).

    Returns None only when the user declines or cancels setup. Waits for Ubuntu
    registration and readiness in the same launch, before downloading the model.
    """
    from tkinter import messagebox
    folder = runtime.verify_bundle(Path(base))
    distros = runtime.available_distros()
    location = wsl_install_location(base)

    supported = [name for name in distros if name in ("Ubuntu-22.04", "Ubuntu-24.04", "Ubuntu")]
    if not supported:
        reason = (
            "No WSL2 Linux distribution was found."
            if not distros else
            "No supported Ubuntu distribution was found. The game will install a separate Ubuntu 22.04 environment and leave your other WSL distributions untouched."
        )
        if not messagebox.askyesno(
            "Set up Inkling CUDA",
            reason + "\n\nInstall WSL2 + Ubuntu 22.04 beside the game on this drive? "
            "Windows will request administrator approval and may require a restart. "
            "This setup does not install a Linux NVIDIA driver.",
        ):
            return None
        launch_wsl_install(location)
        distro = DISTRO
        wait_for_registration = True
    else:
        wait_for_registration = False
        if preferred in supported:
            distro = preferred
        elif "Ubuntu-22.04" in supported:
            distro = "Ubuntu-22.04"
        elif len(supported) == 1:
            distro = supported[0]
        else:
            distro = "Ubuntu-24.04" if "Ubuntu-24.04" in supported else "Ubuntu"

    if not _wait_for_ubuntu_dialog(distro, wait_for_registration=wait_for_registration):
        return None

    # Verify GPU passthrough before downloading CUDA packages or the 8.49 GB model.
    runtime.choose_cache_budget(runtime.wsl_gpu_snapshot(distro))

    if not cuda_libraries_ready(distro):
        if not messagebox.askyesno(
            "Install CUDA runtime libraries",
            "Ubuntu is ready, but its CUDA 12 runtime libraries are missing.\n\n"
            "Install NVIDIA's CUDA 12.6 runtime libraries inside this Ubuntu distribution? "
            "This requires an Internet connection and may use a few GB of disk space. "
            "It installs runtime libraries only, NOT a Linux NVIDIA driver.",
        ):
            return None
        _install_progress_dialog(distro)

    runtime_path = runtime.preflight(distro, folder)
    return distro, runtime_path
