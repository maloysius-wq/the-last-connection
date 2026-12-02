"""Consent-based launcher model selection; no manual config editing."""
from __future__ import annotations
from pathlib import Path
import json
import os
import queue
import threading
from portable.runtime import (INKLING_PROFILE, INKLING_MODEL_FILENAME,
                              download_inkling_model, RuntimeSetupError)
from portable.inkwell_setup import prepare_inkwell as prepare_inkwell_default


def restore_previous_profile(config):
    result = dict(config)
    if result.get("dialogue_profile") == INKLING_PROFILE:
        previous = result.pop("inkling_previous_dialogue_profile", None)
        if previous is None:
            result.pop("dialogue_profile", None)
        else:
            result["dialogue_profile"] = previous
    result["inkling_offer_seen"] = True
    result.pop("inkling_runtime", None)
    result.pop("inkwell_distro", None)
    return result


def select_verified_inkling(config, model):
    result = dict(config)
    if result.get("dialogue_profile") != INKLING_PROFILE:
        result["inkling_previous_dialogue_profile"] = result.get("dialogue_profile")
    result.update(dialogue_profile=INKLING_PROFILE,
                  inkling_model_path=str(model), inkling_offer_seen=True)
    return result


def write_config_atomic(path, config):
    path = Path(path)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, path)


def choose_upgrade(base, config, *, force=False, choose=None, install=None, prepare_inkwell=None, report_error=None):
    """Return candidate config only; caller commits after successful initialization."""
    if not (base / "runtime/inkling/vulkan/llama-server.exe").is_file():
        return dict(config)
    if not force and (config.get("inkling_offer_seen") or
                      config.get("dialogue_profile") == INKLING_PROFILE):
        return dict(config)
    has_inkwell = (base / "runtime/inkwell-patched/inkwell").is_file()
    install = install or install_dialog
    selected = (choose(config.get("dialogue_profile") == INKLING_PROFILE) if choose else
                model_choice_dialog(config.get("dialogue_profile") == INKLING_PROFILE, has_inkwell))
    if selected == "previous":
        return restore_previous_profile(config)
    if selected not in ("inkling", "inkwell"):
        return dict(config)
    distro = None
    if selected == "inkwell":
        try:
            if not has_inkwell:
                raise RuntimeError("Experimental Inkwell runtime not installed.")
            prepared = (prepare_inkwell or prepare_inkwell_default)(base, config.get("inkwell_distro"))
            if prepared is None:
                return dict(config)
            distro, _ = prepared
        except Exception as exc:
            if report_error:
                report_error(str(exc))
            else:
                from tkinter import messagebox
                messagebox.showerror("Inkwell prerequisites unavailable", str(exc) + "\n\nYour current model is unchanged. Choose native Vulkan Inkling or your previous model from the shortcut.")
            return dict(config)
    model = install(base)
    if model is None:
        return dict(config)
    result = select_verified_inkling(config, model)
    result["inkling_runtime"] = "inkwell" if selected == "inkwell" else "llama.cpp"
    if distro:
        result["inkwell_distro"] = distro
    return result


def model_choice_dialog(active, has_inkwell=False):
    import tkinter as tk
    from tkinter import ttk
    root = tk.Tk()
    root.title("The Last Connection | Local intelligence upgrade")
    root.geometry("570x350" if has_inkwell else "510x270")
    root.resizable(False, False)
    result = ["cancel"]
    def finish(value):
        result[0] = value
        root.destroy()
    ttk.Label(root, text="ELI / LOCAL INTELLIGENCE", font=("Segoe UI", 15, "bold")).pack(pady=(20,10))
    ttk.Label(root, text="Try Inkling 2 Mini, the new experimental dialogue model.\n"
              "One-time download: approximately 8.49 GB to this game drive.\n"
              "Your Qwen model, saves and voice settings remain intact.\n"
              "GPU performance is not yet validated; you can switch back.",
              wraplength=470, justify="center").pack(padx=20,pady=(0,14))
    if has_inkwell:
        ttk.Button(root, text="Try Inkling + Inkwell (guided WSL2 setup)", command=lambda:finish("inkwell")).pack(pady=4)
    ttk.Button(root, text="Try Inkling via native Windows Vulkan", command=lambda:finish("inkling")).pack(pady=4)
    ttk.Button(root, text="Use previous dialogue model", command=lambda:finish("previous")).pack(pady=4)
    ttk.Button(root, text="Not now", command=lambda:finish("cancel")).pack(pady=4)
    root.protocol("WM_DELETE_WINDOW",lambda:finish("cancel"))
    root.mainloop()
    return result[0]


def install_dialog(base, downloader=download_inkling_model):
    import tkinter as tk
    from tkinter import ttk, messagebox
    root = tk.Tk()
    root.title("The Last Connection | Installing Inkling")
    root.geometry("520x230")
    root.resizable(False, False)
    ttk.Label(root,text="Upgrading Eli's local intelligence",font=("Segoe UI",15,"bold")).pack(pady=(20,12))
    stage = ttk.Label(root,text="Preparing model installation...")
    stage.pack()
    bar = ttk.Progressbar(root, length=440, maximum=100, mode="determinate")
    bar.pack(pady=14)
    detail = ttk.Label(root,text="Stored on the game drive. No cloud inference.")
    detail.pack()
    cancelled = threading.Event()
    messages = queue.Queue()
    result = [None]
    def cancel():
        cancelled.set()
        button.configure(state="disabled")
        stage.configure(text="Stopping safely. Partial download will be kept.")
    button = ttk.Button(root,text="Cancel",command=cancel)
    button.pack(pady=16)
    root.protocol("WM_DELETE_WINDOW",cancel)
    def worker():
        try:
            model = downloader(base, progress=lambda *args: messages.put(("progress",args)),
                               cancelled=cancelled.is_set)
            messages.put(("done",model))
        except Exception as exc:
            messages.put(("error",str(exc)))
    def poll():
        latest = None
        try:
            while True:
                event, value = messages.get_nowait()
                if event == "progress":
                    latest = value
                elif event == "done":
                    if not cancelled.is_set():
                        result[0] = value
                    root.destroy()
                    return
                elif event == "error":
                    if not cancelled.is_set():
                        messagebox.showerror("Model installation incomplete",value,parent=root)
                    root.destroy()
                    return
        except queue.Empty:
            pass
        if latest and not cancelled.is_set():
            title, done, total = latest
            stage.configure(text=title)
            bar["value"] = min(100,100*done/total) if total else 0
            detail.configure(text=f"{done/1e9:.2f} GB" + (f" / {total/1e9:.2f} GB" if total else ""))
        root.after(100,poll)
    thread = threading.Thread(target=worker,daemon=True)
    thread.start()
    root.after(100,poll)
    root.mainloop()
    thread.join()
    return result[0]
