"""Shared Windows/WSL2 runtime checks and owned Inkwell process lifetime."""
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import time
import uuid
from portable.inkwell_probe import build_wsl_command, STOP_SCRIPT, ready, port_free

def verify_bundle(root):
    folder=root/"runtime"/"inkwell-patched"
    manifest=json.loads((folder/"files.sha256.json").read_text(encoding="utf-8-sig"))
    if not isinstance(manifest,dict) or "inkwell" not in manifest or not any(p.startswith("lib/") for p in manifest):
        raise RuntimeError("Invalid runtime manifest.")
    for name,expected in manifest.items():
        p=folder/name
        if not p.is_relative_to(folder) or ".." in Path(name).parts or Path(name).is_absolute():
            raise RuntimeError("Invalid runtime manifest path.")
        with p.open("rb") as f:
            if hashlib.file_digest(f,"sha256").hexdigest()!=expected:
                raise RuntimeError("Runtime file failed checksum: "+name)
    return folder

def decode_wsl(data):
    if b"\x00" in data or data.startswith(b"\xff\xfe"):
        return data.decode("utf-16-le").replace("\ufeff","").strip()
    return data.decode("utf-8",errors="replace").strip()

def wsl(distro,*args,timeout=30,user=None):
    command=["wsl.exe","--distribution",distro]
    if user:
        command.extend(["--user",user])
    command.extend(["--exec",*args])
    result=subprocess.run(command,capture_output=True,timeout=timeout,
                          creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if result.returncode:
        raise RuntimeError(decode_wsl(result.stderr or result.stdout) or "WSL command failed")
    return decode_wsl(result.stdout)

def available_distros():
    result=subprocess.run(["wsl.exe","--list","--quiet"],capture_output=True,timeout=20,
                          creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if result.returncode:
        return []
    return [line.strip() for line in decode_wsl(result.stdout).splitlines() if line.strip()]

def preflight(distro,folder):
    runtime=wsl(distro,"wslpath","-a",str(folder))
    # No shell interpolation of the path. Check dependencies before the 8.49 GB download.
    wsl(distro,"bash","-c",r'''
set -eu
runtime="$1"
case "$(uname -r)" in *microsoft*WSL2*|*microsoft-standard*) ;; *) echo 'WSL2 required' >&2; exit 2;; esac
test -e /dev/dxg || { echo 'WSL GPU is unavailable' >&2; exit 3; }
if [ -x /usr/lib/wsl/lib/nvidia-smi ]; then /usr/lib/wsl/lib/nvidia-smi -L >/dev/null || { echo 'Windows NVIDIA driver is not exposing the GPU to WSL' >&2; exit 6; }
elif command -v nvidia-smi >/dev/null 2>&1; then nvidia-smi -L >/dev/null || { echo 'NVIDIA GPU is unavailable inside WSL' >&2; exit 6; }
else echo 'WSL cannot find the Windows-provided NVIDIA driver. Update the Windows NVIDIA driver; do not install a Linux driver.' >&2; exit 6; fi
export LD_LIBRARY_PATH="$runtime/lib:/usr/lib/wsl/lib:${LD_LIBRARY_PATH:-}"
for dir in /usr/local/cuda/lib64 /usr/local/cuda-12*/lib64 /usr/local/cuda-12*/targets/x86_64-linux/lib; do
  if [ -f "$dir/libcudart.so.12" ] || [ -f "$dir/libcublas.so.12" ] || [ -f "$dir/libcublasLt.so.12" ]; then
    export LD_LIBRARY_PATH="$dir:$LD_LIBRARY_PATH"
  fi
done
test -x "$runtime/inkwell" || { echo 'Runtime is not executable on this mounted drive' >&2; exit 4; }
ldd "$runtime/inkwell" > /dev/null
if ldd "$runtime/inkwell" | grep -q 'not found'; then ldd "$runtime/inkwell" >&2; exit 5; fi
"$runtime/inkwell" --help >/dev/null
''',"tlc-preflight",runtime,timeout=60)
    return runtime


def choose_existing_distro(base, preferred=None, *, distros=None, check=None):
    folder=verify_bundle(base)
    distros=available_distros() if distros is None else distros
    check=check or preflight
    if not distros:
        raise RuntimeError("No existing WSL2 distribution. Inkling with Inkwell requires WSL2 and CUDA 12 Linux runtime libraries.")
    # Only one distro may be auto-selected. Never start arbitrary distributions.
    if preferred in distros:
        selected=preferred
    elif len(distros)==1:
        selected=distros[0]
    else:
        import tkinter as tk
        from tkinter import ttk
        root=tk.Tk()
        root.title("Choose WSL2 distribution")
        result=[None]
        value=tk.StringVar(value=distros[0])
        ttk.Label(root,text="Select the installed WSL2 distribution for local dialogue.").pack(padx=20,pady=12)
        ttk.Combobox(root,textvariable=value,values=distros,state="readonly").pack(padx=20,pady=8)
        def select():
            result[0]=value.get()
            root.destroy()
        ttk.Button(root,text="Use selected distribution",command=select).pack(pady=10)
        root.mainloop()
        selected=result[0]
        if selected is None:
            raise RuntimeError("WSL2 selection cancelled.")
    return selected,check(selected,folder)



def wsl_gpu_snapshot(distro):
    try:
        probe=wsl(distro,"bash","-lc","test -x /usr/lib/wsl/lib/nvidia-smi && echo yes || echo no")
        command="/usr/lib/wsl/lib/nvidia-smi" if probe=="yes" else "nvidia-smi"
        output=wsl(distro,command,"--query-gpu=index,memory.total,memory.used,memory.free",
                   "--format=csv,noheader,nounits",timeout=15)
    except (RuntimeError,OSError,subprocess.TimeoutExpired) as exc:
        raise RuntimeError("WSL2 cannot access the NVIDIA GPU. Update the Windows NVIDIA driver with WSL support; do not install a Linux NVIDIA driver.") from exc
    rows=[]
    try:
        for line in output.splitlines():
            index,total,used,free=(int(value.strip()) for value in line.split(","))
            rows.append({"index":index,"total_mib":total,"used_mib":used,"free_mib":free})
    except (ValueError,TypeError) as exc:
        raise RuntimeError("WSL could not parse NVIDIA GPU memory information. Update the Windows NVIDIA driver with WSL support.") from exc
    if not rows:
        raise RuntimeError("WSL did not report an NVIDIA GPU. Update the Windows NVIDIA driver with WSL support.")
    return rows


def choose_cache_budget(devices):
    # Conservative starting point, not a hard VRAM allocation limit. Refuse
    # unsupported hardware instead of silently falling back to CPU.
    if not devices:
        raise RuntimeError("Cannot measure NVIDIA GPU memory with nvidia-smi.")
    if len(devices)!=1:
        raise RuntimeError("Experimental Inkwell currently requires one NVIDIA GPU.")
    gpu=devices[0]
    if gpu["total_mib"]<6000 or gpu["free_mib"]<4608:
        raise RuntimeError("Not enough free NVIDIA GPU memory for the experimental 3584 MiB cache budget.")
    return 3584


class OwnedWslProcess:
    """Popen-compatible owner; stop only processes with this launch's token."""
    def __init__(self, proc,distro,token):
        self.proc=proc
        self.distro=distro
        self.token=token
        self.pid=proc.pid

    @property
    def returncode(self):
        return self.proc.returncode

    def poll(self):
        return self.proc.poll()

    def wait(self,timeout=None):
        return self.proc.wait(timeout=timeout)

    def terminate(self):
        try:
            wsl(self.distro,"bash","-c",STOP_SCRIPT,"tlc-inkwell-stop",self.token,timeout=15)
        except (RuntimeError,OSError,subprocess.TimeoutExpired):
            pass
        finally:
            if self.proc.poll() is None:
                self.proc.terminate()

    def kill(self):
        if self.proc.poll() is None:
            self.proc.kill()


def start_inkwell_server(base, model, config, log, *, progress=lambda message:None,
                         cancelled=lambda:False, env=None, popen=subprocess.Popen):
    if not port_free():
        raise RuntimeError("Local inference port is already in use.")
    folder=verify_bundle(base)
    distro=config.get("inkwell_distro")
    if not distro or distro not in available_distros():
        raise RuntimeError("Selected WSL distribution is no longer available.")
    runtime=preflight(distro,folder)
    model_path=wsl(distro,"wslpath","-a",str(model))
    cap=choose_cache_budget(wsl_gpu_snapshot(distro))
    token=uuid.uuid4().hex
    args=build_wsl_command(distro,runtime,model_path,cap,token)
    # The standalone test has a 120-minute ceiling; gameplay can last longer.
    args[6]=args[6].replace("120m", "12h", 1)
    log.write("\n[Inkwell] Starting experimental local WSL2 inference, cache budget "+str(cap)+" MiB\n")
    log.flush()
    proc=OwnedWslProcess(popen(args,stdout=log,stderr=subprocess.STDOUT,
                               creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)),distro,token)
    success=False
    try:
        deadline=time.monotonic()+600
        while time.monotonic()<deadline:
            if cancelled():
                raise RuntimeError("Inkwell startup cancelled.")
            if proc.poll() is not None:
                raise RuntimeError("Inkwell exited during startup; see llama-server.log.")
            if ready():
                success=True
                return proc,"inkwell-cuda-wsl",[]
            progress("Starting experimental Inkwell GPU runtime...")
            time.sleep(0.5)
        raise RuntimeError("Inkwell startup timed out.")
    finally:
        if not success:
            from portable.supervisor import stop_child
            stop_child(proc)
