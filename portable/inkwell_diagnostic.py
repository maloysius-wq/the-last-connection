"""Experimental one-click Windows GPU diagnostic, not the production launcher.

Uses the same download/verification dialog as the Inkling installer. Nothing
changes the selected dialogue profile, existing model, voice settings or saves.
No WSL installation, distribution import, driver change, or admin elevation.
"""
from pathlib import Path
import argparse
import hashlib
import json
import subprocess
import sys
import threading
import time
from portable.inkwell_probe import run_probe, port_free
from portable.model_upgrade import install_dialog
from tools.replay_neutral_intelligence import run
from tools.replay_neutral_scene import FIXTURE, PERSONA

def bundle_root():
    return Path(sys.executable).resolve().parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parents[1]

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

def wsl(distro,*args,timeout=30):
    command=["wsl.exe","--distribution",distro,"--exec",*args]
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
export LD_LIBRARY_PATH="$runtime/lib:/usr/lib/wsl/lib:${LD_LIBRARY_PATH:-}"
for dir in /usr/local/cuda/lib64 /usr/local/cuda-12*/lib64 /usr/local/cuda-12*/targets/x86_64-linux/lib; do
  if [ -f "$dir/libcudart.so.12" ]; then export LD_LIBRARY_PATH="$dir:$LD_LIBRARY_PATH"; break; fi
done
test -x "$runtime/inkwell" || { echo 'Runtime is not executable on this mounted drive' >&2; exit 4; }
ldd "$runtime/inkwell" > /dev/null
if ldd "$runtime/inkwell" | grep -q 'not found'; then ldd "$runtime/inkwell" >&2; exit 5; fi
"$runtime/inkwell" --help >/dev/null
''',"tlc-preflight",runtime,timeout=60)
    return runtime

def main():
    if len(sys.argv)>1 and sys.argv[1]=="--internal-replay":
        p=argparse.ArgumentParser()
        p.add_argument("--profile",choices=("inkwell_grammar",),required=True)
        p.add_argument("--model",required=True)
        p.add_argument("--suite",required=True)
        p.add_argument("--output",type=Path,required=True)
        a=p.parse_args(sys.argv[2:])
        run(a.profile,a.model,a.output,a.suite)
        return 0
    if "--self-test" in sys.argv:
        assert FIXTURE.is_file() and PERSONA.is_file()
        verify_bundle(bundle_root())
        print("Diagnostic assets and runtime manifest verified.")
        return 0
    import tkinter as tk
    from tkinter import ttk,filedialog,messagebox
    root=tk.Tk()
    root.withdraw()
    try:
        if sys.platform!="win32":
            raise RuntimeError("Windows/WSL2 diagnostic only.")
        if not port_free():
            raise RuntimeError("Close The Last Connection before testing.")
        folder=verify_bundle(bundle_root())
        distros=available_distros()
        if not distros:
            raise RuntimeError("No existing WSL distribution detected. No Windows components were installed.")
        if not messagebox.askyesno("Experimental Inkwell diagnostic",
            "Run an isolated, local GPU test of Inkling? This may download the verified 8.49 GB model to your game drive. "
            "It does not change your game profile, voice settings or saves. Existing WSL2 CUDA support is required.",parent=root):
            return 0
        root.deiconify()
        root.title("The Last Connection | Inkwell diagnostic")
        root.geometry("570x290")
        ttk.Label(root,text="ELI / GPU COMPATIBILITY TEST",font=("Segoe UI",15,"bold")).pack(pady=15)
        ttk.Label(root,text="Choose an existing WSL2 distribution:").pack()
        distro=tk.StringVar(value=distros[0])
        ttk.Combobox(root,values=distros,textvariable=distro,state="readonly").pack(pady=8)
        status=tk.StringVar(value="No game settings will be changed.")
        ttk.Label(root,textvariable=status,wraplength=510,justify="center").pack(pady=8)
        active=[False]
        def close():
            if not active[0]:
                root.destroy()
        root.protocol("WM_DELETE_WINDOW",close)
        def begin():
            base=filedialog.askdirectory(title="Select your existing The Last Connection installation",parent=root)
            if not base:
                return
            base=Path(base)
            if not (base/"TheLastConnectionGame.exe").is_file():
                messagebox.showerror("Game not found","Select the existing game folder.",parent=root)
                return
            button.configure(state="disabled")
            active[0]=True
            status.set("Checking WSL2 and CUDA prerequisites...")
            selected=distro.get()
            events=[]
            lock=threading.Lock()
            def post(event,value):
                with lock:events.append((event,value))
            def preflight_worker():
                try:post("preflight",preflight(selected,folder))
                except Exception as e:post("error",str(e))
            def poll():
                with lock:
                    pending=events[:];events.clear()
                for event,value in pending:
                    if event=="preflight":
                        root.withdraw()
                        model=install_dialog(base)
                        root.deiconify()
                        if model is None:
                            active[0]=False
                            status.set("Model installation cancelled.")
                            button.configure(state="normal")
                            return
                        status.set("Running local GPU inference and recording diagnostics. See the log folder for details.")
                        def probe_worker():
                            try:
                                model_path=wsl(selected,"wslpath","-a",str(model))
                                output=base/"logs"/("inkwell-probe-"+str(time.time_ns()))
                                report=run_probe(selected,value,model_path,3584,output,"smoke")
                                post("done",str(output))
                            except Exception as e:post("error",str(e))
                        threading.Thread(target=probe_worker,daemon=True).start()
                    elif event in ("done","error"):
                        active[0]=False
                        button.configure(state="normal")
                        status.set("Diagnostic completed." if event=="done" else "Diagnostic did not complete.")
                        if event=="done":
                            messagebox.showinfo("Diagnostic complete","Reports saved to:\n"+value+"\n\nSemantic review and shared GPU testing are still required.",parent=root)
                        else:messagebox.showerror("Diagnostic stopped",value,parent=root)
                        return
                root.after(200,poll)
            threading.Thread(target=preflight_worker,daemon=True).start()
            root.after(200,poll)
        button=ttk.Button(root,text="Select game folder and test",command=begin)
        button.pack(pady=12)
        root.mainloop()
        return 0
    except Exception as exc:
        messagebox.showerror("Inkwell diagnostic unavailable",str(exc),parent=root)
        root.destroy()
        return 1

if __name__=="__main__":
    sys.exit(main())
