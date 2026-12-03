"""WSL2-only opt-in diagnostic. No installation, system changes, or live-game writes.

The caller must supply an already provisioned WSL2 distribution, exact pinned
patched Inkwell v0.1.3 runtime directory and local model. Never terminate a distribution
or other processes. The actual GPU test cannot run on ordinary hosted CI.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
import uuid
from urllib import request

PINNED_RELEASE = "v0.1.3-tlc-grammar"
BUILD_RUN = 47166078129
MODEL_SHA256 = "2f953a44281cf861b19ccfdb2ce65f7648e1e92bda4af3729893604fd907c544"
CAPS = (3584, 4096, 5120)
SERVER_SCRIPT = r"""
set -eu
runtime="$1"; model="$2"; cap="$3"; token="$4"
test -f "$runtime/inkwell" && test -d "$runtime/lib"
test -f "$model"
# Measure exactly the same model as the successful llama.cpp regression.
printf '%s  %s\n' "2f953a44281cf861b19ccfdb2ce65f7648e1e92bda4af3729893604fd907c544" "$model" | sha256sum -c -
# Check WSL-side loopback too; never attach to another server.
if (echo >/dev/tcp/127.0.0.1/8877) 2>/dev/null; then echo "Inkwell port occupied" >&2; exit 5; fi
case "$(uname -r)" in *microsoft*WSL2*|*microsoft-standard*) ;; *) echo 'WSL2 required' >&2; exit 2;; esac
export LD_LIBRARY_PATH="$runtime/lib:/usr/lib/wsl/lib:${LD_LIBRARY_PATH:-}"
for dir in /usr/local/cuda/lib64 /usr/local/cuda-12*/lib64 /usr/local/cuda-12*/targets/x86_64-linux/lib; do
  if [ -f "$dir/libcudart.so.12" ]; then export LD_LIBRARY_PATH="$dir:$LD_LIBRARY_PATH"; break; fi
done
if ldd "$runtime/inkwell" | grep -q 'not found'; then ldd "$runtime/inkwell"; exit 3; fi
test -e /dev/dxg || { echo 'WSL GPU is unavailable'; exit 4; }
export INKWELL_VRAM_CAP_MB="$cap" INKWELL_RUNTIME_RESERVE_MB=128
# Pinned v0.1.3 chunked prefill dereferences EXL3 descriptors even for
# GGUF IQ2_XXS (runner.rs:6302). Its serial teacher-forced prompt path
# dispatches GGUF projections through ggml MMQ instead.
# Keep CUDA enabled; do not bypass the structured inference gate.
export GGML_PASCAL_GRAPHS=1 INKWELL_NO_PREFILL=1 RUST_BACKTRACE=1
echo "Inkwell GGUF compatibility: serial prompt processing (CUDA), chunked EXL3 prefill disabled"
export TLC_INKWELL_PROBE_TOKEN="$token"
unset INKWELL_NO_VRAMCAP INKWELL_NO_CACHE_BUDGET
# A time limit also protects against abandoned diagnostic processes.
timeout --signal=TERM --kill-after=8s 120m "$runtime/inkwell" serve "$model" --host 127.0.0.1 --port 8877 --ctx 4096 --effort none &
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
        r=subprocess.run(["nvidia-smi","--query-gpu=index,memory.total,memory.used,memory.free",
                          "--format=csv,noheader,nounits"],capture_output=True,text=True,timeout=5)
        if r.returncode!=0:
            return None
        rows=[]
        for line in r.stdout.splitlines():
            index,total,used,free=(int(v.strip()) for v in line.split(","))
            rows.append({"index":index,"total_mib":total,"used_mib":used,"free_mib":free})
        return rows or None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


EXPECTED_COUNTS={"smoke":7,"isolated":22,"continuous":24,"all":46}


def summarize_regression(report,suite):
    rows=report.get("results",[])
    expected=EXPECTED_COUNTS[suite]
    valid=(report.get("profile")=="inkwell_grammar" and report.get("partial") is False
           and len(rows)==expected and len({row.get("case") for row in rows})==expected
           and all(row.get("exact_plan") is True and row.get("usable") is True for row in rows))
    times=sorted(row["elapsed_ms"] for row in rows if type(row.get("elapsed_ms")) is int)
    return {"structural_pass":valid,"expected":expected,"total":len(rows),
            "exact_plans":sum(row.get("exact_plan") is True for row in rows),
            "usable_replies":sum(row.get("usable") is True for row in rows),
            "median_ms":times[len(times)//2] if times else None,
            "max_ms":max(times) if times else None,
            "semantic_review_required":True}


def record_sample(samples,start,phase):
    rows=gpu_snapshot()
    if rows:
        samples.append({"seconds":round(time.monotonic()-start,3),"phase":phase,"devices":rows})


def summarize_samples(samples):
    devices={}
    for sample in samples:
        for row in sample["devices"]:
            dev=devices.setdefault(row["index"],{"peak_sampled_used_mib":0,"minimum_sampled_free_mib":row["free_mib"],"total_mib":row["total_mib"]})
            dev["peak_sampled_used_mib"]=max(dev["peak_sampled_used_mib"],row["used_mib"])
            dev["minimum_sampled_free_mib"]=min(dev["minimum_sampled_free_mib"],row["free_mib"])
    return devices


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
    output.mkdir(parents=True,exist_ok=False)
    token=uuid.uuid4().hex
    start=time.monotonic()
    samples=[]
    record_sample(samples,start,"before")
    report={"runtime":PINNED_RELEASE,"build_run":BUILD_RUN,"cache_budget_mib":cap,"gpu_before":gpu_snapshot(),
            "model":model,"suite":suite,"status":"starting",
            "note":"Standalone probe; no Godot or Chatterbox coexistence measurement. Cache budget is not a hard process VRAM limit."}
    proc=None
    try:
        with (output/"inkwell-server.log").open("w",encoding="utf-8") as log:
            proc=subprocess.Popen(build_wsl_command(distro,runtime,model,cap,token),
                                  stdout=log,stderr=subprocess.STDOUT)
            for i in range(600):
                if i%3==0:
                    record_sample(samples,start,"startup")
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
            with (output/"replay.log").open("w",encoding="utf-8") as replay_log:
                replay_command=([sys.executable,"--internal-replay"] if getattr(sys,"frozen",False)
                                else [sys.executable,"-m","tools.replay_neutral_intelligence"])
                replay=subprocess.Popen(replay_command+["--profile","inkwell_grammar","--model",model,"--suite",suite,
                              "--output",str(output/"regression.json")],
                              stdout=replay_log,stderr=subprocess.STDOUT)
                try:
                    deadline=time.monotonic()+ (2400 if suite=="smoke" else 6300)
                    while replay.poll() is None:
                        if time.monotonic()>deadline:
                            raise TimeoutError("Regression deadline exceeded")
                        if proc.poll() is not None:
                            raise RuntimeError("Inkwell stopped during replay")
                        record_sample(samples,start,"inference")
                        time.sleep(1)
                finally:
                    if replay.poll() is None:
                        replay.kill()
                        replay.wait()
            report.update(returncode=replay.returncode,gpu_after=gpu_snapshot())
            if replay.returncode!=0:
                raise RuntimeError("Regression exited unsuccessfully; see replay.log")
            summary=summarize_regression(json.loads((output/"regression.json").read_text(encoding="utf-8")),suite)
            report["regression"]=summary
            if not summary["structural_pass"]:
                raise RuntimeError("Regression structural gate failed")
            report["status"]="completed"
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
        record_sample(samples,start,"after_shutdown")
        report["gpu_sample_count"]=len(samples)
        report["gpu_sampled_extrema"]=summarize_samples(samples)
        (output/"gpu_samples.json").write_text(json.dumps(samples,indent=2),encoding="utf-8")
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
