"""WSL2-only opt-in diagnostic. No installation, system changes, or live-game writes.

The caller must supply an already provisioned WSL2 distribution, exact pinned
Inkwell v0.1.3 runtime directory and local model. Never terminate a distribution
or other processes. The actual GPU test cannot run on ordinary hosted CI.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import uuid
from urllib import request

PINNED_RELEASE = "v0.1.3"
PINNED_ARCHIVE_SHA256 = "71c5987dd66b1204d267b4e3f9465a611441d08061c9565c1f1044aceb7675a3"
CAPS = (3584, 4096, 5120)
SERVER_SCRIPT = r"""
set -eu
runtime="$1"; model="$2"; cap="$3"; token="$4"
test -f "$runtime/inkwell" && test -d "$runtime/lib"
test -e "$model"
case "$(uname -r)" in *microsoft*WSL2*|*microsoft-standard*) ;; *) echo 'WSL2 required' >&2; exit 2;; esac
export LD_LIBRARY_PATH="$runtime/lib:/usr/lib/wsl/lib:${LD_LIBRARY_PATH:-}"
for dir in /usr/local/cuda/lib64 /usr/local/cuda-12*/lib64 /usr/local/cuda-12*/targets/x86_64-linux/lib; do
  if [ -f "$dir/libcudart.so.12" ]; then export LD_LIBRARY_PATH="$dir:$LD_LIBRARY_PATH"; break; fi
done
if ldd "$runtime/inkwell" | grep -q 'not found'; then ldd "$runtime/inkwell"; exit 3; fi
test -e /dev/dxg || { echo 'WSL GPU is unavailable'; exit 4; }
export INKWELL_VRAM_CAP_MB="$cap" INKWELL_RUNTIME_RESERVE_MB=128
export GGML_PASCAL_GRAPHS=1 INKWELL_PREFILL_CHUNK=1024
export TLC_INKWELL_PROBE_TOKEN="$token"
unset INKWELL_NO_VRAMCAP INKWELL_NO_CACHE_BUDGET
# A time limit also protects against abandoned diagnostic processes.
timeout --signal=TERM --kill-after=8s 45m "$runtime/inkwell" serve "$model" --host 127.0.0.1 --port 8877 --ctx 4096 --effort none &
pid=$!
trap 'kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true' EXIT HUP INT TERM
wait "$pid"
"""
STOP_SCRIPT = r"""
set -eu
token="$1"
for f in /proc/[0-9]*/environ; do
  [ -r "$f" ] || continue
  if tr '\000' '\n' <"$f" 2>/dev/null | grep -Fxq "TLC_INKWELL_PROBE_TOKEN=$token"; then
    pid="${f#/proc/}"; pid="${pid%/environ}"
    kill -TERM "$pid" 2>/dev/null || true
  fi
done
"""


def validate_cap(cap):
    if type(cap) is not int or cap not in CAPS:
        raise ValueError("Select a reviewed cache budget: 3584, 4096 or 5120 MiB")
    return cap


def build_wsl_command(distro, runtime, model, cap, token="diagnostic"):
    validate_cap(cap)
    if not isinstance(distro, str) or not distro.strip() or distro.startswith("-"):
        raise ValueError("Select an existing WSL2 distribution")
    for value in (runtime, model):
        if not isinstance(value,str) or not value.startswith("/") or "\x00" in value:
            raise ValueError("Absolute Linux paths required")
    return ["wsl.exe","--distribution",distro,"--exec","bash","-c",SERVER_SCRIPT,
            "tlc-inkwell-probe",runtime,model,str(cap),token]


def gpu_snapshot():
    try:
        r=subprocess.run(["nvidia-smi","--query-gpu=memory.total,memory.used,memory.free",
                          "--format=csv,noheader,nounits"],capture_output=True,text=True,timeout=5)
        return r.stdout.strip() if r.returncode==0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def port_free():
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1",8877))
            return True
        except OSError:
            return False


def ready():
    try:
        opener=request.build_opener(request.ProxyHandler({}))
        with opener.open("http://127.0.0.1:8877/health",timeout=1) as res:
            return json.loads(res.read(4096)).get("status")=="ok"
    except (OSError,ValueError):
        return False


def run_probe(distro, runtime, model, cap, output, suite):
    if sys.platform!="win32":
        raise RuntimeError("This probe targets Windows with an existing WSL2 CUDA environment.")
    if not port_free():
        raise RuntimeError("Local inference port is occupied. Close the game before standalone testing.")
    output.mkdir(parents=True,exist_ok=True)
    token=uuid.uuid4().hex
    start=time.monotonic()
    report={"runtime":PINNED_RELEASE,"cache_budget_mib":cap,"gpu_before":gpu_snapshot(),
            "model":model,"suite":suite,"status":"starting",
            "note":"Standalone probe; no Godot or Chatterbox coexistence measurement. Cache budget is not a hard process VRAM limit."}
    proc=None
    try:
        with (output/"inkwell-server.log").open("w",encoding="utf-8") as log:
            proc=subprocess.Popen(build_wsl_command(distro,runtime,model,cap,token),
                                  stdout=log,stderr=subprocess.STDOUT)
            for _ in range(300):
                if proc.poll() is not None:
                    raise RuntimeError("Inkwell exited; see inkwell-server.log")
                if ready():
                    break
                time.sleep(1)
            else:
                raise RuntimeError("Inkwell startup timed out")
            report.update(status="running",startup_seconds=round(time.monotonic()-start,2),
                          gpu_loaded=gpu_snapshot())
            (output/"probe.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
            r=subprocess.run([sys.executable,"-m","tools.replay_neutral_intelligence",
                              "--profile","inkwell","--model",model,"--suite",suite,
                              "--output",str(output/"regression.json")],timeout=2400)
            report.update(status="completed" if r.returncode==0 else "failed",returncode=r.returncode,
                          gpu_after=gpu_snapshot())
    except Exception as exc:
        report.update(status="failed",error=str(exc))
        raise
    finally:
        if proc is not None:
            # Only the processes bearing the random token from this invocation.
            try:
                subprocess.run(["wsl.exe","--distribution",distro,"--exec","bash","-c",STOP_SCRIPT,
                                "tlc-inkwell-stop",token],timeout=15,check=False)
            except (OSError,subprocess.TimeoutExpired):
                pass
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
        (output/"probe.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    return report


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--distro",required=True)
    parser.add_argument("--runtime",required=True)
    parser.add_argument("--model",required=True)
    parser.add_argument("--cap",type=int,choices=CAPS,default=3584)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--suite",choices=("smoke","isolated","continuous","all"),default="smoke")
    args=parser.parse_args()
    print(json.dumps(run_probe(args.distro,args.runtime,args.model,args.cap,args.output.resolve(),args.suite),indent=2))
