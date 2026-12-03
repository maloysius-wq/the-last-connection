"""Windows updater cleanup. Never terminate processes by name or arbitrary PID."""
from __future__ import annotations

from contextlib import contextmanager
import ctypes
import hashlib
import os
from pathlib import Path
import subprocess
import time

from portable.update_service import UpdateError


def image_belongs_to_install(image, base):
    """Use full resolved paths, not names, prefixes or command-line substrings."""
    try:
        root = os.path.normcase(str(Path(base).resolve()))
        candidate = os.path.normcase(str(Path(image).resolve()))
        return candidate != root and os.path.commonpath([root, candidate]) == root
    except (OSError, ValueError, RuntimeError):
        return False


def stop_install_processes(base, progress=None):
    """Terminate verified installation-local executables using the queried handle.

    The updater is outside the install directory. Windows system processes,
    shells, Explorer, other games and other installs are never killed.
    """
    if os.name != "nt":
        return []
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    ps = ctypes.WinDLL("psapi", use_last_error=True)
    ps.EnumProcesses.argtypes = (ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    ps.EnumProcesses.restype = wintypes.BOOL
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.OpenProcess.restype = wintypes.HANDLE
    k.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    k.QueryFullProcessImageNameW.restype = wintypes.BOOL
    k.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    k.TerminateProcess.restype = wintypes.BOOL
    k.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    k.CloseHandle.restype = wintypes.BOOL
    count = 1024
    while True:
        pids = (wintypes.DWORD * count)()
        used = wintypes.DWORD()
        if not ps.EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(used)):
            raise OSError(ctypes.get_last_error(), "Cannot enumerate Windows processes")
        if used.value < ctypes.sizeof(pids):
            break
        count *= 2
        if count > 131072:
            raise UpdateError("Unexpected Windows process count.")
    stopped = []
    # Query and terminate through the same handle: PID reuse cannot redirect a kill.
    for pid in pids[:used.value // ctypes.sizeof(wintypes.DWORD)]:
        if not pid or pid == os.getpid():
            continue
        handle = k.OpenProcess(0x1000 | 0x0001 | 0x00100000, False, pid)
        if not handle:
            continue
        try:
            buf = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(buf))
            if not k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                continue
            image = buf.value
            if not image_belongs_to_install(image, base):
                continue
            if k.WaitForSingleObject(handle, 0) == 0:
                continue
            if progress:
                progress("Closing leftover game process: " + Path(image).name + " (PID " + str(pid) + ")")
            if k.TerminateProcess(handle, 1):
                k.WaitForSingleObject(handle, 5000)
                stopped.append(pid)
            elif progress:
                progress("Windows refused to close game process PID " + str(pid))
        finally:
            k.CloseHandle(handle)
    return stopped


def locking_processes(path):
    """Best-effort Windows Restart Manager diagnostics, never shut apps down."""
    if os.name != "nt" or not Path(path).is_file():
        return []
    from ctypes import wintypes as w
    class Unique(ctypes.Structure):
        _fields_ = [("pid", w.DWORD), ("started", w.FILETIME)]
    class Info(ctypes.Structure):
        _fields_ = [("process", Unique), ("name", w.WCHAR * 256),
                    ("service", w.WCHAR * 64), ("kind", ctypes.c_int),
                    ("status", w.ULONG), ("session", w.DWORD), ("restartable", w.BOOL)]
    try:
        rm = ctypes.WinDLL("rstrtmgr")
        rm.RmStartSession.argtypes = (ctypes.POINTER(w.DWORD), w.DWORD, w.LPWSTR)
        rm.RmRegisterResources.argtypes = (w.DWORD, w.UINT, ctypes.POINTER(w.LPCWSTR),
                                           w.UINT, ctypes.POINTER(Unique), w.UINT, ctypes.POINTER(w.LPCWSTR))
        rm.RmGetList.argtypes = (w.DWORD, ctypes.POINTER(w.UINT), ctypes.POINTER(w.UINT),
                                ctypes.POINTER(Info), ctypes.POINTER(w.DWORD))
        rm.RmEndSession.argtypes = (w.DWORD,)
        session = w.DWORD()
        key = ctypes.create_unicode_buffer(33)
        if rm.RmStartSession(ctypes.byref(session), 0, key):
            return []
        try:
            files = (w.LPCWSTR * 1)(str(Path(path).resolve()))
            if rm.RmRegisterResources(session, 1, files, 0, None, 0, None):
                return []
            needed, count, reasons = w.UINT(), w.UINT(), w.DWORD()
            code = rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), None, ctypes.byref(reasons))
            for _ in range(3):
                if code != 234 or not 0 < needed.value <= 4096:
                    break
                count = w.UINT(needed.value)
                rows = (Info * count.value)()
                code = rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), rows, ctypes.byref(reasons))
                if code == 0:
                    return [f"{row.name or 'Unknown process'} (PID {row.process.pid})" for row in rows[:count.value]]
            return []
        finally:
            rm.RmEndSession(session)
    except (OSError, ValueError, AttributeError):
        return []


WSL_STOP = r'''
set -eu
target="$(readlink -f -- "$1")"
for entry in /proc/[0-9]*/exe; do
    actual="$(readlink -- "$entry" 2>/dev/null || true)"
    [ "$actual" = "$target" ] || [ "$actual" = "$target (deleted)" ] || continue
    pid="${entry#/proc/}"; pid="${pid%/exe}"
    # Recheck ownership immediately before signalling. No distro-wide shutdown.
    actual="$(readlink -- "$entry" 2>/dev/null || true)"
    [ "$actual" = "$target" ] || [ "$actual" = "$target (deleted)" ] || continue
    kill -TERM "$pid" 2>/dev/null || true
    for i in 1 2 3 4 5; do
        [ -e "$entry" ] || break
        sleep .2
    done
    actual="$(readlink -- "$entry" 2>/dev/null || true)"
    if [ "$actual" = "$target" ] || [ "$actual" = "$target (deleted)" ]; then
        kill -KILL "$pid" 2>/dev/null || true
    fi
    echo "Stopped installation-owned Inkwell PID $pid"
done
'''


def stop_install_wsl(base, progress=None):
    """Only running distros; only this installation's exact Inkwell binary."""
    if os.name != "nt":
        return
    exe = Path(base) / "runtime" / "inkwell-patched" / "inkwell"
    if not exe.is_file():
        return
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    def run(args):
        return subprocess.run(["wsl.exe", *args], capture_output=True, timeout=15, creationflags=flags)
    def decode(data):
        return data.decode("utf-16-le" if b"\\x00" in data else "utf-8", errors="replace").replace("\\ufeff", "").strip()
    try:
        result = run(["--list", "--running", "--quiet"])
        if result.returncode:
            return
        for distro in decode(result.stdout).splitlines():
            distro = distro.strip()
            if not distro or distro.startswith("-"):
                continue
            prefix = ["--distribution", distro, "--exec"]
            translated = run(prefix + ["wslpath", "-a", str(exe)])
            if translated.returncode:
                continue
            path = decode(translated.stdout)
            if not path.startswith("/"):
                continue
            result = run(prefix + ["bash", "-c", WSL_STOP, "tlc-update-cleanup", path])
            if progress and result.stdout:
                progress(decode(result.stdout)[:300])
    except (OSError, subprocess.TimeoutExpired) as exc:
        if progress:
            progress("Optional WSL cleanup could not complete: " + str(exc)[:160])


@contextmanager
def installation_lock(base):
    """OS-released exclusive lock outside the installation, per canonical path."""
    if os.name != "nt":
        yield
        return
    import msvcrt
    key = hashlib.sha256(os.path.normcase(str(Path(base).resolve())).encode("utf-8")).hexdigest()[:20]
    path = Path(base).parent / (".TheLastConnection-update-" + key + ".lock")
    with path.open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise UpdateError("An updater is already running for this installation.") from exc
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
