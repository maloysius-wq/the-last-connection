"""Start an all-in-one Windows build without Ollama, system Python or Godot editor.

Build this as a PyInstaller onedir app. All runtime files stay beside the
executable on the selected drive. No system-wide services are installed.
"""
from __future__ import annotations

import json
import logging
import faulthandler
import os
import re
import shutil
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid
from urllib import request, error

from ai_bridge.agent import Agent, LlamaCppBackend, SessionStore
from ai_bridge.recovery import RecoveryAgent, RecoveryBackend
from ai_bridge.scene_dialogue import IsolatedSceneBackend, IsolatedSceneCandidate
from ai_bridge.neutral_scene import NeutralSceneBackend, NeutralSceneCandidate
from ai_bridge.neutral_intelligence import NeutralIntelligenceCandidate
from ai_bridge.inkling_experiment import InklingNeutralBackend
from ai_bridge.inkwell_experiment import InkwellGrammarBackend
from portable.inkwell_runtime import start_inkwell_server
from ai_bridge.server import create_handler
from ai_bridge.voice import LocalVoiceService, VoiceError, VoiceUnavailable, resolve_voice_engine
from portable.supervisor import ModelSupervisor, exit_status, stop_child
from portable.diagnostics import begin_launch
from portable.runtime import (RuntimeSetupError, download_default_model, runtime_candidates,
                              start_model_server, MODEL_FILENAME, INKLING_PROFILE,
                              INKLING_MODEL_FILENAME, is_gguf)
from portable.update_service import UpdateService, TAG_RE
from portable.model_upgrade import choose_upgrade, restore_previous_profile, write_config_atomic
from http.server import ThreadingHTTPServer


class PortableSetupError(RuntimeError):
    pass


class ExperimentalStartupError(PortableSetupError):
    pass


def app_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def resource_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parents[1]


def find_gguf_candidates(base: Path, extra_roots: tuple[Path, ...] = ()) -> list[Path]:
    """Reuse files in-place; do not silently select an ambiguous/different model."""
    roots = (base / "models", *extra_roots)
    matches: list[Path] = []
    for root in roots:
        if root.is_dir():
            try:
                matches.extend(p.resolve() for p in root.rglob("*.gguf")
                               if p.is_file() and p.name != INKLING_MODEL_FILENAME and not any(
                                   part.lower().startswith("chatterbox-nano") for part in p.relative_to(root).parts))
            except (OSError, PermissionError):
                continue
    return sorted(set(matches))


def select_model(base: Path, config: dict, candidates: list[Path] | None = None,
                 chooser=None) -> Path:
    """Never download or duplicate model weights. Ask the user if ambiguous."""
    model_value = config.get("model_path", "")
    if model_value:
        model = Path(os.path.expandvars(str(model_value))).expanduser()
        if model.is_file() and model.suffix.lower() == ".gguf":
            return model.resolve()
        raise PortableSetupError(f"Configured GGUF model was not found: {model}")
    if candidates is None:
        candidates = find_gguf_candidates(base, (Path("D:/LocalForge"),))
    if len(candidates) == 1:
        return candidates[0]
    if chooser is None:
        raise PortableSetupError("Choose an existing .gguf model; no valid model_path is configured.")
    picked = chooser()
    if picked:
        model = Path(picked)
        if model.is_file() and model.suffix.lower() == ".gguf":
            return model.resolve()
    raise PortableSetupError("No GGUF model was selected.")


def select_inkling_model(base: Path, config: dict) -> Path:
    """Explicit experimental model path; never replace the saved Qwen selection."""
    configured = config.get("inkling_model_path") or str(base / "models" / INKLING_MODEL_FILENAME)
    model = Path(os.path.expandvars(str(configured))).expanduser()
    if model.name != INKLING_MODEL_FILENAME or not is_gguf(model):
        raise PortableSetupError("Inkling requires the reviewed " + INKLING_MODEL_FILENAME +
                                 ". Run the optional Inkling setup script or configure inkling_model_path.")
    return model.resolve()


def choose_model_dialog() -> str:
    import tkinter
    from tkinter import filedialog
    root = tkinter.Tk()
    root.withdraw()
    try:
        return filedialog.askopenfilename(
            parent=root, title="Select Eli's local GGUF AI model",
            initialdir=r"D:\LocalForge" if Path("D:/LocalForge").exists() else str(app_directory()),
            filetypes=[("GGUF AI model", "*.gguf")],
        )
    finally:
        root.destroy()


def notify(text: str, title: str = "The Last Connection", error: bool = False) -> None:
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10 if error else 0x40)
    else:
        print(f"{title}: {text}", file=sys.stderr if error else sys.stdout)


def _ready(url: str) -> bool:
    try:
        with request.urlopen(url, timeout=1) as response:
            return response.status == 200 and json.loads(response.read(1000)).get("status") == "ok"
    except (OSError, ValueError, error.URLError):
        return False


def build_dialogue_backend(config: dict) -> LlamaCppBackend:
    """Use the neutral-scene planner by default for new and existing installs.

    Older profiles remain explicitly selectable for controlled local comparison.
    """
    profile = config.get("dialogue_profile")
    if profile == INKLING_PROFILE:
        return InkwellGrammarBackend(wsl_distro=config.get("inkwell_distro")) if config.get("inkling_runtime")=="inkwell" else InklingNeutralBackend()
    if profile not in ("isolated_scene", "separated_dialogue", "quality_baseline",
                       "nov23_recovery", "nov23_exact", "experimental"):
        # Missing, blank, or unrecognized profile: use the current implementation.
        return NeutralSceneBackend()
    if profile == "isolated_scene":
        return IsolatedSceneBackend()
    if profile == "separated_dialogue":
        return LlamaCppBackend(separate_understanding=True)
    if profile == "quality_baseline":
        return LlamaCppBackend()
    if profile != "experimental":
        return RecoveryBackend(exact_context=profile == "nov23_exact")
    return LlamaCppBackend(
        compact=config.get("compact_dialogue", False) is True,
        canonical_streaming=True,
        streaming=config.get("stream_dialogue", True) is not False,
        cache_reuse=64 if config.get("reuse_prompt_chunks", True) is not False else 0)


def dialogue_agent_type(backend):
    if isinstance(backend, InklingNeutralBackend):
        return NeutralIntelligenceCandidate
    if isinstance(backend, NeutralSceneBackend):
        return NeutralSceneCandidate
    if isinstance(backend, IsolatedSceneBackend):
        return IsolatedSceneCandidate
    return RecoveryAgent if isinstance(backend, RecoveryBackend) else Agent


def warm_dialogue(messages=None) -> dict:
    """Exercise actual local token generation, never a player/session turn."""
    started = time.monotonic()
    payload = {"model": "tlc-eli", "messages": [
        {"role": "user", "content": "Reply with one word: ready."}],
        "max_tokens": 2, "temperature": 0, "stream": False, "cache_prompt": False}
    if messages:
        # Prime the actual production static prefix instead of a tiny unrelated
        # greeting. A discarded token never enters player conversation history.
        payload.update(messages=messages, cache_prompt=True, n_cache_reuse=64)
    req = request.Request("http://127.0.0.1:8877/v1/chat/completions",
                          json.dumps(payload).encode("utf-8"),
                          {"Content-Type": "application/json"}, method="POST")
    try:
        with request.urlopen(req, timeout=60 if messages else 20) as response:
            reply = json.loads(response.read(64_000))
        if not reply.get("choices") or int(reply.get("usage", {}).get("completion_tokens", 0)) < 1:
            raise ValueError("No generated token confirmed")
        state = {"status": "ready"}
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        # Optional preflight: never invent success or block normal play forever.
        state = {"status": "failed", "reason": type(exc).__name__}
    state["seconds"] = round(time.monotonic() - started, 3)
    return state


def warm_inkling(backend) -> dict:
    """Exercise actual structured inference while the selected voice is resident."""
    started = time.monotonic()
    try:
        result = backend.original.plan_goals([
            {"role": "system", "content": "You are Eli in a locked maintenance room. Reply to the player. No physical actions requested."},
            {"role": "user", "content": "Hello Eli, can you hear me?"}])
        if (result.get("kind") != "conversation" or result.get("goals") != [] or
            not isinstance(result.get("speech"), str) or not result["speech"].strip()):
            raise ValueError("Invalid dialogue startup probe")
        state = {"status": "ready"}
    except Exception as exc:
        state = {"status": "failed", "reason": str(exc),
                 "cause": str(exc.__cause__)[:300] if exc.__cause__ else ""}
    state["seconds"] = round(time.monotonic() - started, 3)
    return state


def gpu_memory_snapshot():
    """Optional aggregate NVIDIA VRAM measurements, not a reservation guarantee."""
    try:
        result = subprocess.run(["nvidia-smi", "--query-gpu=memory.total,memory.used,memory.free",
                                 "--format=csv,noheader,nounits"], capture_output=True, text=True,
                                timeout=5, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if result.returncode == 0:
            return [dict(zip(("total_mib","used_mib","free_mib"),
                             map(int,line.split(",")))) for line in result.stdout.strip().splitlines()]
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return []


def run_inkling_probe(backend, process, log, phase, progress=lambda message:None):
    """Test real structured inference and record resource/process evidence by phase."""
    before = gpu_memory_snapshot()
    result = {}
    def worker():
        result.update(warm_inkling(backend))
    thread = threading.Thread(target=worker, daemon=True)
    started = time.monotonic()
    thread.start()
    while thread.is_alive():
        progress("Verifying Inkling " + phase + " (" + str(int(time.monotonic()-started)) + "s)")
        thread.join(timeout=0.1)
    report = result or {"status": "failed", "reason": "Probe worker returned no result"}
    report.update(phase=phase, gpu_before=before, gpu_after=gpu_memory_snapshot(),
                  process_exit_code=process.poll())
    if report["process_exit_code"] is not None:
        report["status"] = "failed"
        report.setdefault("reason", "Inference process exited")
    log.write("\n[The Last Connection] Inkling startup probe: " + json.dumps(report) + "\n")
    log.flush()
    return report


def require_inkling_probe(report):
    if report.get("status") != "ready":
        raise PortableSetupError("Inkling failed its " + str(report.get("phase", "startup")) +
            " inference probe: " + str(report.get("reason", "Unknown failure"))[:300] +
            (" (" + str(report["cause"])[:300] + ")" if report.get("cause") else "") +
            ("; process exit code " + str(report["process_exit_code"]) if report.get("process_exit_code") is not None else "") +
            ". See logs/llama-server.log. The previous configuration is preserved.")


def read_voice_settings(path: Path) -> dict:
    """Read only scalar [voice] settings from Godot's ConfigFile, never rewrite saves."""
    settings = {"engine": "auto", "profile": "default", "threads": 0,
                "muted": False, "text_only": False}
    if not path.is_file():
        return settings
    section = ""
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if re.fullmatch(r"\[[A-Za-z0-9_]+\]", line):
            section = line[1:-1]
        elif section == "voice" and "=" in line:
            key, value = (part.strip() for part in line.split("=", 1))
            if key not in settings:
                continue
            try:
                parsed = json.loads(value)
            except ValueError:
                continue
            if type(parsed) is type(settings[key]):
                settings[key] = parsed
    settings["threads"] = max(0, min(32, settings["threads"]))
    return settings


def warm_selected_voice(service, settings: dict) -> dict:
    """Exercise the saved persistent voice in the same service used by the bridge."""
    started = time.monotonic()
    engine = settings["engine"]
    options = {key: settings[key] for key in ("engine", "profile", "threads")}
    report = {"settings": options, "status": "skipped", "engine": engine}
    try:
        if settings["muted"] or settings["text_only"]:
            report["reason"] = "speech disabled by saved preference"
        else:
            available = service.status()
            selected = resolve_voice_engine(engine, available)
            if selected == "piper":
                # Piper and Whisper are per-request CLI processes, not persistent
                # models: no retained inference state to warm before launch.
                if not available["piper_ready"]:
                    raise VoiceUnavailable("Piper is not installed.")
                report.update(status="not_required", engine="piper")
            elif selected == "auto" and not available["tts_ready"]:
                report["reason"] = "optional voice not installed"
            else:
                service.synthesize("I'm listening.", "calm", warmup_only=True, **dict(options, engine=selected))
                expected = "nano" if selected in ("auto", "nano_cpu") else selected
                if service.last_engine != expected:
                    raise VoiceUnavailable("Selected voice did not report readiness.")
                report.update(status="ready", engine=expected)
    except (VoiceError, VoiceUnavailable, OSError, RuntimeError, ValueError) as exc:
        report.update(status="failed", reason=str(exc)[:300])
    report["seconds"] = round(time.monotonic() - started, 3)
    return report


def choose_startup_voice_failure(report: dict, splash) -> str:
    """No hidden fallback or in-game cold start after a failed preflight."""
    if sys.platform != "win32":
        return "quit"
    from tkinter import messagebox
    choice = messagebox.askyesnocancel(
        "Eli's voice did not initialize",
        str(report.get("reason", "See voice log.")) +
        "\n\nYes: retry before entering the game.\n"
        "No: enter with speech disabled for this launch.\n"
        "Cancel: close the game.",
        parent=splash)
    return "retry" if choice is True else "without_speech" if choice is False else "quit"


def run_startup_voice(service, settings, progress, splash=None, choose=choose_startup_voice_failure):
    """Wait for the bounded worker to finish, keeping the loading window responsive."""
    while True:
        result = {}
        def run():
            result.update(warm_selected_voice(service, settings))
        worker = threading.Thread(target=run, daemon=True)
        started = time.monotonic()
        worker.start()
        while worker.is_alive():
            progress("Initializing Eli's voice (" + str(int(time.monotonic() - started)) + "s)")
            worker.join(timeout=0.1)
        report = result or {"status": "failed", "reason": "Voice warmup did not return."}
        if report["status"] != "failed":
            return report
        choice = choose(report, splash)
        if choice == "retry":
            continue
        if choice == "without_speech":
            return dict(report, status="disabled")
        return dict(report, status="cancelled")


def _available_port(port: int) -> bool:
    import socket
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def make_loading_window():
    """Small visible indication while the local CPU model initializes."""
    if sys.platform != "win32":
        return None
    import tkinter
    window = tkinter.Tk()
    window.title("The Last Connection")
    window.geometry("470x155")
    window.resizable(False, False)
    tkinter.Label(window, text="Establishing connection with Eli...", font=("Segoe UI", 12, "bold")).pack(pady=(20, 5))
    window.stage_label = tkinter.Label(window, text="Loading local AI...", font=("Segoe UI", 10), wraplength=440)
    window.stage_label.pack(pady=(0, 6))
    tkinter.Label(window, text="The game opens after initialization. No cloud inference.",
                  font=("Segoe UI", 9)).pack(pady=(0, 12))
    window.protocol("WM_DELETE_WINDOW", lambda: None)
    window.update()
    return window


def download_with_progress(base: Path) -> Path:
    """One-time download after the player explicitly approves the ~2.5GB file."""
    import tkinter
    root = tkinter.Tk()
    root.title("Installing Eli's AI model")
    root.geometry("460x140")
    root.resizable(False, False)
    label = tkinter.Label(root, text="Downloading Qwen3 4B Q4_K_M into this game folder...", wraplength=440)
    label.pack(pady=(24, 12))
    detail = tkinter.Label(root, text="Stored under models/ beside the game, not in C: AppData.")
    detail.pack()
    last_update = [0.0]

    def show_progress(done: int, expected: int | None) -> None:
        now = time.monotonic()
        if now - last_update[0] < 0.15 and (not expected or done < expected):
            return
        last_update[0] = now
        mb = done / 1_000_000
        label.config(text=(f"Downloading Eli's model: {mb:.0f} MB"
                           + (f" / {expected / 1_000_000:.0f} MB" if expected else "")))
        root.update()
    try:
        root.update()
        return download_default_model(base, progress=show_progress)
    finally:
        root.destroy()


def choose_or_install_model(base: Path, config: dict,
                            chooser=choose_model_dialog,
                            downloader=download_with_progress,
                            ask=None) -> Path:
    """Existing model or explicit user-approved model download, no LocalForge dependency."""
    saved = config.get("model_path", "")
    if saved:
        try:
            return select_model(base, config)
        except PortableSetupError:
            # A copied game may have an old drive letter/model path.
            config.pop("model_path", None)
    candidates = find_gguf_candidates(base, (Path("D:/LocalForge"),))
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        return select_model(base, {}, candidates=candidates, chooser=chooser)
    if ask is None:
        if sys.platform != "win32":
            raise PortableSetupError("Choose a local GGUF model to start.")
        import ctypes
        ask = lambda: ctypes.windll.user32.MessageBoxW(
            None, "No GGUF model was found.\n\nYES: Download the default Qwen3 4B (~2.5 GB) into the game's models folder. Internet is needed ONCE.\n\nNO: Choose an existing GGUF file on this computer.\n\nCANCEL: Exit without downloading.",
            "The Last Connection | First-time model setup", 0x23)
    selection = ask()
    if selection == 6:
        return downloader(base)
    if selection == 7:
        return select_model(base, {}, candidates=[], chooser=chooser)
    raise PortableSetupError("Model setup cancelled. Nothing was downloaded.")


def start_update_helper(base: Path, tag: str) -> None:
    """Run independent updater outside the install folder before launcher exits."""
    if not TAG_RE.fullmatch(tag):
        raise PortableSetupError("Invalid update identifier. Check for updates again.")
    updater = base / "TheLastConnectionUpdater.exe"
    if not updater.is_file():
        raise PortableSetupError("Updater executable is missing. Re-extract the complete portable ZIP.")
    helper_dir = base.parent / (".TheLastConnection-updater-" + uuid.uuid4().hex)
    helper_dir.mkdir(parents=True, exist_ok=False)
    helper = helper_dir / "TheLastConnectionUpdater.exe"
    shutil.copy2(updater, helper)
    # PyInstaller onefile must unpack outside the folder we're about to swap.
    temp = helper_dir / "temp"
    temp.mkdir(parents=True, exist_ok=True)
    helper_env = os.environ.copy()
    helper_env["TEMP"] = str(temp)
    helper_env["TMP"] = str(temp)
    helper_env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    subprocess.Popen([
        str(helper), "--base", str(base), "--tag", tag,
        "--parent-pid", str(os.getpid()),
    ], cwd=str(base.parent), env=helper_env,
       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))



def main(*, force_previous=False, requested_model=None):
    base = app_directory()
    saves = base / "user_data"
    logs = base / "logs"
    saves.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    config_path = base / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}
    if not isinstance(config, dict):
        raise PortableSetupError("config.json must contain a JSON object")
    game = base / "TheLastConnectionGame.exe"
    if not game.is_file():
        raise PortableSetupError("TheLastConnectionGame.exe is missing. Re-extract the complete portable ZIP.")
    # Keep the prior profile on disk until the chosen model and voice have initialized.
    saved_config = dict(config)
    if force_previous:
        config = restore_previous_profile(config)
    elif sys.platform == "win32":
        config = choose_upgrade(base, config, force=requested_model is not None or "--choose-dialogue" in sys.argv,
                                choose=(lambda _active: requested_model) if requested_model is not None else None)
    inkling = config.get("dialogue_profile") == INKLING_PROFILE
    inkwell = inkling and config.get("inkling_runtime") == "inkwell"
    if not inkwell:
        runtime_candidates(base, config.get("acceleration", "auto"), inkling=inkling)
    if inkling:
        model = select_inkling_model(base, config)
    else:
        model = choose_or_install_model(base, config)
        config["model_path"] = str(model)

    if not _available_port(8877) or not _available_port(8765):
        raise PortableSetupError("Another program is using a required local port (8877 or 8765). Close the other process and retry.")

    # This is intentionally a single-use owner: all children stop when game closes.
    windows_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    log_offsets = {name: (logs / name).stat().st_size if (logs / name).is_file() else 0
                   for name in ("llama-server.log", "game.log", "launcher.log")}
    if LAUNCH_OFFSETS:
        log_offsets = dict(LAUNCH_OFFSETS)
    model_log = (logs / "llama-server.log").open("a", encoding="utf-8")
    env = os.environ.copy()
    env["TEMP"] = str(base / "temp")
    env["TMP"] = str(base / "temp")
    (base / "temp").mkdir(exist_ok=True)
    server_proc = None
    supervisor = None
    bridge = None
    bridge_thread = None
    voice_service = None
    splash = None
    game_exit_code = 0
    game_started = False
    requested_dialogue = []
    dialogue_lock = threading.Lock()
    def queue_dialogue(selection):
        with dialogue_lock:
            if requested_dialogue:
                raise ValueError("A dialogue restart is already requested.")
            if pending_update.exists():
                raise ValueError("An update is already requested.")
            requested_dialogue.append(selection)
        return {"ok": True}
    pending_update = base / "updates" / "request.json"
    # Do not act on stale requests from a prior interrupted session.
    if pending_update.exists():
        pending_update.unlink()
    try:
        splash = make_loading_window()
        def loading_notice(message: str) -> None:
            if splash:
                splash.title("The Last Connection | " + message)
                splash.stage_label.config(text=message)
                splash.update()

        # Voice warmup runs after the dialogue model is resident, using the
        # player's saved engine/profile from Godot rather than guessing here.
        gpu_before = gpu_memory_snapshot() if inkling else []
        voice_service = LocalVoiceService(base)
        def start_selected(cancelled=lambda:False, progress=lambda message:None):
            if inkwell:
                return start_inkwell_server(base, model, config, model_log, progress=progress,
                                             cancelled=cancelled, env=env)
            return start_model_server(base, model, config, model_log, _ready,
                                      progress=progress, env=env, cancelled=cancelled)
        server_proc, acceleration, failed_attempts = start_selected(progress=loading_notice)
        # llama.cpp's own load-time warmup does not necessarily exercise
        # the chat endpoint. Generate a tiny discarded completion first.
        loading_notice("Warming up dialogue and prompt cache...")
        # Use the current dialogue implementation unless explicitly overridden.
        backend = build_dialogue_backend(config)
        experimental_dialogue = config.get("dialogue_profile") == "experimental"
        dialogue_profile = (backend.profile if isinstance(backend, RecoveryBackend) else
                            "experimental" if experimental_dialogue else
                            "quality_baseline" if not backend.separate_understanding else "separated_dialogue")
        agent_type = dialogue_agent_type(backend)
        agent = agent_type(backend, SessionStore(saves / "sessions"),
                           resource_directory() / "data" / "characters" / "eli.json")
        dialogue_warmup = {"status": "skipped"}
        if not inkling and config.get("dialogue_warmup", True) is not False:
            warm_result = {}
            def run_warmup():
                if experimental_dialogue:
                    messages = agent._messages({}, "Reply with one word: ready.",
                                               goal=True, world={"objects": {}})
                    warm_result.update(warm_dialogue(backend.prepare_goal_messages(messages)))
                else:
                    # Match the old short, uncached startup probe; no production
                    # context priming, explicit KV shifts or speculative speech.
                    warm_result.update(warm_dialogue())
            worker = threading.Thread(target=run_warmup, daemon=True)
            worker.start()
            while worker.is_alive():
                if splash:
                    splash.update()
                worker.join(timeout=0.05)
            dialogue_warmup = warm_result or {"status": "failed"}
        model_log.write("\n[The Last Connection] Dialogue profile: " + dialogue_profile + "\n")
        model_log.write("\n[The Last Connection] Dialogue warmup: " + json.dumps(dialogue_warmup) + "\n")
        model_log.flush()
        if server_proc.poll() is not None:
            raise PortableSetupError("Dialogue server exited during startup. See logs/llama-server.log.")
        if inkwell:
            # Establish dialogue-only health before allocating Nano GPU memory.
            # If the engine is already broken, do not spend minutes warming voice.
            dialogue_warmup = run_inkling_probe(backend, server_proc, model_log,
                                               "before voice initialization", loading_notice)
            require_inkling_probe(dialogue_warmup)
        voice_settings = read_voice_settings(saves / "tlc_save.cfg")
        voice_report = run_startup_voice(voice_service, voice_settings, loading_notice, splash)
        voice_service.startup_report = voice_report
        if voice_report["status"] == "cancelled":
            return 1
        if inkling:
            dialogue_warmup = run_inkling_probe(backend, server_proc, model_log,
                                               "with voice initialized", loading_notice)
        model_log.write("\n[The Last Connection] Voice startup: " + json.dumps(voice_report) + "\n")
        model_log.flush()
        def restart_model(cancelled):
            return start_selected(cancelled=cancelled)
        supervisor = ModelSupervisor(server_proc, acceleration, restart_model,
            logs / "runtime-status.json", {
                "dialogue_profile": dialogue_profile,
                "model_filename": model.name,
                "dialogue_runtime": "v0.1.3-tlc-grammar" if inkwell else ("b12927-inkling" if inkling else "standard"),
                "inkwell_experimental": inkwell,
                "gpu_before": gpu_before,
                "gpu_after_voice_and_dialogue": gpu_memory_snapshot() if inkling else [],
                "dialogue_warmup": dialogue_warmup,
                "voice_warmup": voice_report,
                "cache_ram_mib": config.get("cache_ram_mib", 0),
                "failed_attempts": failed_attempts,
            })

        if voice_report["status"] == "cancelled":
            return 1
        if server_proc.poll() is not None:
            raise PortableSetupError("Dialogue server exited during voice initialization. See logs/llama-server.log.")
        # Only persist the selection after successful local initialization.
        if inkling:
            require_inkling_probe(dialogue_warmup)
        if config != saved_config:
            write_config_atomic(config_path, config)
        loading_notice("Opening the game...")
        if splash:
            splash.destroy()
            splash = None
        handler = create_handler(agent, "inkwell" if inkwell else "llama.cpp", updater=UpdateService(base),
                                 voice=voice_service, runtime_status=supervisor.status,
                                 log_directory=logs, log_offsets=log_offsets, dialogue_request=queue_dialogue)
        def start_bridge():
            instance = ThreadingHTTPServer(("127.0.0.1", 8765), handler)
            thread = threading.Thread(target=instance.serve_forever, daemon=True,
                                      name="local-http-bridge")
            thread.start()
            logging.info("Local bridge listening on port 8765")
            return instance, thread
        bridge, bridge_thread = start_bridge()
        with (logs / "game.log").open("a", encoding="utf-8") as game_log:
            child = subprocess.Popen([str(game)], cwd=str(base), env=env, stdout=game_log,
                                     stderr=subprocess.STDOUT)
            game_started = True
            bridge_restarts = 0
            while child.poll() is None:
                supervisor.tick(child)
                if child.poll() is not None:
                    break
                if not bridge_thread.is_alive() and bridge_restarts < 1:
                    logging.error("Bridge serving thread exited; rebuilding local listener")
                    bridge.server_close()
                    bridge_restarts += 1
                    try:
                        bridge, bridge_thread = start_bridge()
                    except OSError:
                        logging.exception("Bridge restart failed")
                try:
                    child.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    pass
            game_exit_code = child.wait()
            supervisor.game_exited(game_exit_code)
    except Exception as exc:
        if inkling and not game_started:
            raise ExperimentalStartupError(str(exc)) from exc
        raise
    finally:
        if splash:
            splash.destroy()
        if voice_service:
            voice_service.close()
        if bridge:
            if bridge_thread and bridge_thread.is_alive():
                bridge.shutdown()
            bridge.server_close()
        if bridge_thread:
            bridge_thread.join(timeout=5)
        if supervisor:
            supervisor.close()
        elif server_proc:
            stop_child(server_proc)
            logging.info("Model child stopped: %s", exit_status(server_proc.poll()))
        model_log.close()

    # All game/AI processes and their file handles are now stopped. The separate
    # helper can replace Windows binaries only after this launcher fully exits.
    if pending_update.is_file():
        try:
            data = json.loads(pending_update.read_text(encoding="utf-8"))
            start_update_helper(base, data.get("tag", ""))
            pending_update.unlink()
            return 0
        except (ValueError, OSError, PortableSetupError) as exc:
            notify("Couldn't start the updater; your game is unchanged:\n\n" + str(exc),
                   error=True)
            return 1
    if requested_dialogue and game_exit_code == 0:
        return requested_dialogue[0]
    return game_exit_code


LAUNCH_OFFSETS = {}


def run_logged():
    """PyInstaller --windowed has no console; preserve exceptions and exit codes."""
    global LAUNCH_OFFSETS
    logs = app_directory() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / "launcher.log"
    LAUNCH_OFFSETS = begin_launch(logs)
    with path.open("a", encoding="utf-8", buffering=1) as output:
        original_out, original_err = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = output
        logging.basicConfig(stream=output, level=logging.INFO,
                            format="%(asctime)s %(levelname)s %(threadName)s %(message)s",
                            force=True)
        faulthandler.enable(file=output, all_threads=True)
        code = 1
        try:
            logging.info("Launcher started (pid=%s)", os.getpid())
            requested_model = None
            while True:
                try:
                    code = main(requested_model=requested_model)
                except ExperimentalStartupError as exc:
                    logging.exception("Experimental dialogue failed before game startup")
                    notify("The experimental dialogue runtime could not initialize:\n\n"+str(exc)+
                           "\n\nStarting the previous dialogue model instead. Your Inkling download and saves are preserved.",error=True)
                    code = main(force_previous=True)
                if not isinstance(code, str):
                    break
                requested_model, code = code, 1
                logging.info("Restarting for explicitly selected dialogue model: %s", requested_model)
        except Exception as exc:
            logging.exception("Launcher failed")
            notify(f"Local game runtime failed:\n\n{exc}\n\nSee logs/launcher.log.\nUse the Choose Dialogue Model shortcut to restore the previous model.", error=True)
        finally:
            logging.info("Launcher exiting: %s", exit_status(code))
            faulthandler.disable()
            logging.shutdown()
            sys.stdout, sys.stderr = original_out, original_err
        return code


if __name__ == "__main__":
    sys.exit(run_logged())
