"""Standalone Windows updater executable. Runs outside the game's install folder.

It verifies GitHub release SHA-256, validates the ZIP, replaces managed files
without moving the installation or private data, rolls back on failure, and
relaunches the game.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import time
from urllib import request
import zipfile
import uuid
from portable.update_cleanup import stop_install_processes, stop_install_wsl, installation_lock, locking_processes

from portable.update_service import ASSET_NAME, HASH_NAME, UpdateError, fetch_latest_release, TAG_RE

MAX_ARCHIVE = 1_000_000_000
MAX_UNPACKED = 2_000_000_000
PRESERVE = ("config.json", "user_data", "models", "logs")
REQUIRED = ("TheLastConnection.exe", "TheLastConnectionGame.exe",
            "TheLastConnectionUpdater.exe", "build-info.json")


def wait_for_parent(pid: int, seconds: int = 90) -> None:
    if os.name != "nt" or not pid:
        return
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    SYNCHRONIZE = 0x00100000
    handle = kernel.OpenProcess(SYNCHRONIZE, False, pid)
    if not handle:
        # ERROR_INVALID_PARAMETER means the PID no longer exists. Access
        # denied is not proof the process has stopped.
        if ctypes.get_last_error() == 87:
            return
        raise UpdateError("Cannot confirm the game has closed. Close it and retry the update.")
    try:
        if kernel.WaitForSingleObject(handle, seconds * 1000) != 0:
            raise UpdateError("The game is still open or could not be checked. Close it to finish updating.")
    finally:
        kernel.CloseHandle(handle)


def _response_download(url: str, target: Path, expected_size: int, progress=None, opener=None) -> None:
    opener = opener or request.urlopen
    if not url.startswith("https://github.com/maloysius-wq/the-last-connection/releases/download/"):
        raise UpdateError("Refusing an update from an unknown location.")
    req = request.Request(url, headers={"User-Agent": "TheLastConnection-Updater/1"})
    total = 0
    with opener(req, timeout=60) as response, target.open("wb") as out:
        final_url = response.geturl() if hasattr(response, "geturl") else url
        if not final_url.startswith("https://"):
            raise UpdateError("Update server redirected to an insecure connection.")
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_ARCHIVE:
                raise UpdateError("Update ZIP is unexpectedly large.")
            out.write(chunk)
            if progress:
                progress(f"Downloading update: {total // 1_000_000} MB")
    if total != expected_size:
        raise UpdateError("The download was incomplete. The existing game was not changed.")


def _read_hash(url: str, opener=None) -> str:
    opener = opener or request.urlopen
    if not url.startswith("https://github.com/maloysius-wq/the-last-connection/releases/download/"):
        raise UpdateError("Untrusted checksum location.")
    with opener(request.Request(url, headers={"User-Agent": "TheLastConnection-Updater/1"}), timeout=20) as resp:
        data = resp.read(2048)
    matches = re.findall(r"^([0-9a-fA-F]{64})\s+\*?" + re.escape(ASSET_NAME) + r"\s*$", data.decode("utf-8"), re.M)
    if len(matches) != 1:
        raise UpdateError("Update checksum was missing or invalid.")
    return matches[0].lower()


def _sha256(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        while data := handle.read(1024 * 1024):
            value.update(data)
    return value.hexdigest()


def unpack_verified(archive: Path, staging: Path, expected_tag: str) -> None:
    staging.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(archive) as zf:
        if zf.testzip() is not None:
            raise UpdateError("Downloaded archive is corrupted.")
        members = zf.infolist()
        if len(members) > 20_000 or sum(info.file_size for info in members) > MAX_UNPACKED:
            raise UpdateError("Update archive exceeds safe size limits.")
        for info in members:
            rel = PurePosixPath(info.filename.replace("\\", "/"))
            # Reject traversal, absolute paths, Windows drive syntax and symlinks.
            if (not info.filename or rel.is_absolute() or ".." in rel.parts
                    or ":" in info.filename or not rel.parts or rel.parts[0] in ("", ".")):
                raise UpdateError("Unsafe file path inside update archive.")
            if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                raise UpdateError("Update archive contains an unsupported symbolic link.")
            if rel.parts[0].casefold() in (*PRESERVE, "updates", "temp"):
                raise UpdateError("Update archive attempted to replace private user data.")
        zf.extractall(staging)
    for name in REQUIRED:
        if not (staging / name).is_file():
            raise UpdateError("Incomplete release archive: missing " + name)
    for name in ("TheLastConnection.exe", "TheLastConnectionGame.exe", "TheLastConnectionUpdater.exe"):
        with (staging / name).open("rb") as handle:
            if handle.read(2) != b"MZ":
                raise UpdateError("Invalid Windows executable in the update.")
    try:
        meta = json.loads((staging / "build-info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise UpdateError("Updated version metadata is missing or corrupt.") from exc
    if meta.get("tag") != expected_tag:
        raise UpdateError("The update build version did not match the release.")
    if not any((staging / "runtime/llama" / mode / "llama-server.exe").is_file() for mode in ("cpu", "vulkan")):
        raise UpdateError("Update lacks an inference runtime.")


def rename_with_retry(source: Path, destination: Path, progress=None, *, attempts: int = 61, cleanup=None) -> None:
    """Allow Windows time to release transient file/working-directory locks.

    Never overwrite an existing destination, escalate permissions, or kill
    an unrelated process. Permanent access denial leaves the source intact.
    """
    for attempt in range(attempts):
        if destination.exists():
            raise UpdateError("Refusing to overwrite existing update path: " + str(destination))
        try:
            source.rename(destination)
            return
        except OSError as exc:
            retryable = isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32, 33)
            if not retryable:
                raise
            if attempt + 1 == attempts:
                holders = locking_processes(source)
                detail = (" Lock holders: " + ", ".join(holders)) if holders else ""
                raise UpdateError(
                    "Windows would not release the folder or file: " + str(source) +
                    ". Automatic game-process cleanup and retries were exhausted. "
                    "An external application or Windows permission may still be blocking it." + detail + " Original error: " + str(exc)
                ) from exc
            if cleanup and attempt % 5 == 0:
                cleanup()
            if progress and attempt % 5 == 0:
                progress("Waiting for Windows to release " + source.name + "...")
            time.sleep(1)


def linked_path(path):
    try:
        info = path.lstat()
        return path.is_symlink() or bool(getattr(info, "st_file_attributes", 0) &
            getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    except FileNotFoundError:
        return False


def install_staged(base: Path, staging: Path, backup: Path, progress=None, cleanup=None) -> None:
    """Replace release-managed files, never rename the install root or private data.

    Backup old files before placing new ones; keep unknown top-level files.
    Leave the rollback directory intact if restoration itself fails.
    """
    if backup.exists():
        raise UpdateError("Refusing to overwrite an existing update backup.")
    for name in REQUIRED[:2]:
        if not (base / name).is_file():
            raise UpdateError("This isn't a valid The Last Connection installation.")
    def files_at(path):
        if linked_path(path):
            raise UpdateError("Refusing to traverse a linked update path: " + str(path))
        if path.is_dir():
            for child in path.iterdir():
                yield from files_at(child)
        elif path.exists():
            yield path
    # Enumerate before changing anything, including obsolete files in managed trees.
    roots = list(staging.iterdir())
    protected = {*PRESERVE, "updates", "temp"}
    if any(p.name.casefold() in protected for p in roots):
        raise UpdateError("Release attempted to replace private data.")
    incoming = sorted((p.relative_to(staging) for root in roots for p in files_at(root)),
                      key=lambda p: (p.name == "build-info.json", str(p)))
    old = sorted((p.relative_to(base) for root in roots for p in files_at(base / root.name)), key=str)
    # Reject file/directory layout conflicts rather than deleting directories or links.
    for rel in incoming:
        target = base / rel
        if target.is_dir() or any(p.is_file() for p in target.parents if p != base and base in p.parents):
            raise UpdateError("Existing file layout conflicts with update: " + str(rel))
    backup.mkdir()
    journal = backup / "transaction.json"
    data = {"base": str(base.resolve()), "stage": str(staging.resolve()),
            "old": [p.as_posix() for p in old], "new": [p.as_posix() for p in incoming],
            "committed": False}
    def save_journal():
        tmp = journal.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(data, handle)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(journal)
    save_journal()
    moved_old, moved_new = [], []
    def move(source, target):
        target.parent.mkdir(parents=True, exist_ok=True)
        rename_with_retry(source, target, progress, cleanup=cleanup)
    try:
        for rel in old:
            move(base / rel, backup / "files" / rel)
            moved_old.append(rel)
        for rel in incoming:
            move(staging / rel, base / rel)
            moved_new.append(rel)
        data["committed"] = True
        save_journal()
    except Exception as exc:
        try:
            for rel in reversed(moved_new):
                move(base / rel, staging / rel)
            for rel in reversed(moved_old):
                move(backup / "files" / rel, base / rel)
        except Exception as rollback:
            raise UpdateError("Update rollback was blocked. Original files are retained in " +
                              str(backup) + ". Do not delete this backup. " + str(rollback)) from exc
        data["committed"] = True  # Rollback completed; no original files remain in backup.
        save_journal()
        shutil.rmtree(backup, ignore_errors=True)
        raise
    # The live build is complete. An undeletable obsolete backup cannot block the next update.
    shutil.rmtree(backup, ignore_errors=True)


def recover_interrupted(base, progress=None, cleanup=None):
    """Resume rollback only for a journal explicitly bound to this install."""
    # Windows may report the same folder via an 8.3 short path or its long name.
    # Resolve the installation before comparing it with the canonical journal.
    base = Path(base).resolve()
    for backup in sorted(base.parent.glob(".TheLastConnection-previous-*")):
        journal = backup / "transaction.json"
        if not journal.is_file() or linked_path(backup):
            continue
        try:
            data = json.loads(journal.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # Unknown backup: never delete or guess.
        if data.get("base") != str(base.resolve()) or data.get("committed") is True:
            continue
        stage = Path(data["stage"])
        suffix = backup.name.removeprefix(".TheLastConnection-previous-")
        if (stage.parent != base.parent or stage.name != ".TheLastConnection-staging-" + suffix
                or not stage.is_dir() or linked_path(stage)):
            raise UpdateError("Incomplete rollback staging; original backup retained: " + str(backup))
        def safe_list(key):
            result = []
            for item in data[key]:
                p = PurePosixPath(item)
                if (p.is_absolute() or not p.parts or ".." in p.parts or ":" in item or "\\" in item
                        or p.parts[0].casefold() in (*PRESERVE, "updates", "temp")):
                    raise UpdateError("Unsafe recovery journal; backup retained.")
                result.append(Path(*p.parts))
            return result
        old, new = safe_list("old"), safe_list("new")
        if progress:
            progress("Recovering interrupted update before installing...")
        if cleanup:
            cleanup()
        def restore(source, target):
            # Journal paths may not cross reparse points or escape their roots.
            for p in (source, target, *source.parents, *target.parents):
                if linked_path(p):
                    raise UpdateError("Linked recovery path; backup retained: " + str(p))
            target.parent.mkdir(parents=True, exist_ok=True)
            rename_with_retry(source, target, progress, cleanup=cleanup)
        for rel in reversed(new):
            if not (stage / rel).exists() and (base / rel).is_file():
                restore(base / rel, stage / rel)
        for rel in reversed(old):
            source = backup / "files" / rel
            if source.is_file():
                restore(source, base / rel)
        # After successful rollback no original files remain in the backup.
        data["committed"] = True
        tmp = journal.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(data, handle)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(journal)
        shutil.rmtree(backup, ignore_errors=True)
        shutil.rmtree(stage, ignore_errors=True)


def run_update(base: Path, tag: str, progress=None, getter=fetch_latest_release,
               downloader=_response_download, reader=_read_hash) -> None:
    if not TAG_RE.fullmatch(tag):
        raise UpdateError("Invalid update tag.")
    base = base.resolve()
    if not base.is_dir() or base == base.parent:
        raise UpdateError("Invalid game installation folder.")
    def cleanup():
        stop_install_processes(base, progress)
        stop_install_wsl(base, progress)
    recover_interrupted(base, progress, cleanup)
    if not all((base / name).is_file() for name in REQUIRED[:2]):
        raise UpdateError("Invalid game installation folder. Select the folder containing both game executables.")
    release = getter()
    if release["tag"] != tag:
        raise UpdateError("A newer release is available. Check for updates again.")
    nonce = uuid.uuid4().hex
    stage = base.parent / (".TheLastConnection-staging-" + nonce)
    archive = base.parent / (".TheLastConnection-download-" + nonce + ".zip")
    backup = base.parent / (".TheLastConnection-previous-" + nonce)
    # Legacy backups are unbound to an install; leave them intact.
    try:
        downloader(release["download_url"], archive, release["size"], progress)
        if progress:
            progress("Verifying SHA-256 checksum...")
        if _sha256(archive) != reader(release["checksum_url"]):
            raise UpdateError("Update checksum did not match. Nothing was installed.")
        if progress:
            progress("Checking archive and preparing installation...")
        unpack_verified(archive, stage, tag)
        if progress:
            progress("Installing update and protecting your saves...")
        cleanup()
        install_staged(base, stage, backup, progress, cleanup=cleanup)
    finally:
        if archive.exists():
            try:
                archive.unlink()
            except OSError:
                pass
        if stage.exists() and not backup.exists():
            shutil.rmtree(stage, ignore_errors=True)
        elif stage.exists() and (backup / "transaction.json").is_file():
            try:
                if json.loads((backup / "transaction.json").read_text(encoding="utf-8")).get("committed") is True:
                    shutil.rmtree(stage, ignore_errors=True)
            except (OSError, ValueError):
                pass


def _show_error(message: str) -> None:
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "The Last Connection Update", 0x10)
    else:
        print(message, file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base")
    parser.add_argument("--tag")
    parser.add_argument("--parent-pid", type=int, default=0)
    args = parser.parse_args()
    if not args.base or not args.tag:
        if os.name != "nt":
            parser.error("--base and --tag are required")
        import tkinter
        from tkinter import filedialog, messagebox
        chooser = tkinter.Tk()
        chooser.withdraw()
        try:
            folder = args.base or filedialog.askdirectory(title="Select your The Last Connection installation", mustexist=True)
            if not folder:
                return 0
            args.base = folder
            args.tag = args.tag or fetch_latest_release()["tag"]
            if not messagebox.askyesno("The Last Connection recovery updater",
                "Install the latest verified update into:\n" + folder +
                "\n\nAll processes running from this game installation will close. Saves, models and voice settings remain intact. Continue?"):
                return 0
        except Exception as exc:
            messagebox.showerror("The Last Connection Update", str(exc))
            return 1
        finally:
            chooser.destroy()
    base = Path(args.base).resolve()
    if getattr(sys, "frozen", False) and Path(sys.executable).resolve().is_relative_to(base):
        helper_dir = base.parent / (".TheLastConnection-updater-" + uuid.uuid4().hex)
        helper_dir.mkdir()
        helper = helper_dir / "TheLastConnectionUpdater.exe"
        shutil.copy2(sys.executable, helper)
        env = os.environ.copy()
        env["TEMP"] = env["TMP"] = str(helper_dir)
        # A PyInstaller onefile child must unpack independently.
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        subprocess.Popen([str(helper), "--base", str(base), "--tag", args.tag,
                          "--parent-pid", str(os.getpid())], cwd=str(base.parent), env=env)
        return 0
    # A manually started helper must not hold the game folder as its CWD.
    os.chdir(base.parent)
    log_path = base.parent / ".TheLastConnection-update.log"
    def log(message: str) -> None:
        try:
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(time.strftime("%Y-%m-%d %H:%M:%S") + " " + message + "\n")
        except OSError:
            pass
    window = None
    label = None
    def progress(message: str) -> None:
        log(message)
        if window:
            label.config(text=message)
            window.update()
    try:
        if os.name == "nt":
            import tkinter
            window = tkinter.Tk()
            window.title("The Last Connection | Updating")
            window.geometry("480x120")
            window.resizable(False, False)
            label = tkinter.Label(window, text="Preparing your update...", font=("Segoe UI", 10), wraplength=450)
            label.pack(padx=15, pady=30)
            window.update()
        log("Starting update " + args.tag)
        with installation_lock(base):
            try:
                wait_for_parent(args.parent_pid, seconds=15)
            except UpdateError:
                progress("Launcher did not exit cleanly; closing verified game-owned processes.")
                stop_install_processes(base, progress)
                wait_for_parent(args.parent_pid, seconds=15)
            run_update(base, args.tag, progress=progress)
        log("Installation completed successfully.")
        if window:
            window.destroy()
        subprocess.Popen([str(base / "TheLastConnection.exe")], cwd=str(base))
        return 0
    except Exception as exc:
        log("Update failed: " + repr(exc))
        if window:
            window.destroy()
        _show_error(f"Update failed. Your existing game and saved data should be preserved.\n\n{exc}\n\nDiagnostics: {log_path}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
