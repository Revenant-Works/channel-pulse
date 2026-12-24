from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

APP_EXE = "ChaosTracker.exe"
UPDATER_EXE = "ChaosTrackerUpdater.exe"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log_line(data_dir: Path, message: str) -> None:
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        with open(data_dir / "update-log.txt", "a", encoding="utf-8") as handle:
            handle.write(f"{utc_now()} {message}\n")
    except OSError:
        pass


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(temp, path)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def process_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def wait_for_exit(pid: int, timeout: int = 120) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not process_running(pid):
            return
        time.sleep(0.4)
    raise RuntimeError("Chaos Tracker did not close in time")


def message_box(title: str, message: str, error: bool = False) -> None:
    if os.name != "nt":
        return
    try:
        icon = 0x10 if error else 0x40
        ctypes.windll.user32.MessageBoxW(0, message, title, icon)
    except Exception:
        pass


def verify_package(package: Path, expected_sha256: str | None) -> None:
    if not package.exists():
        raise RuntimeError("The downloaded update package is missing")
    if expected_sha256:
        actual = sha256_file(package)
        if actual.lower() != expected_sha256.lower():
            raise RuntimeError("The downloaded update package failed checksum verification")


def safe_extract_zip(package: Path, destination: Path) -> None:
    root = destination.resolve()
    with zipfile.ZipFile(package) as archive:
        for member in archive.infolist():
            target = (root / member.filename).resolve()
            if target != root and root not in target.parents:
                raise RuntimeError("The update archive contains an unsafe path")
        archive.extractall(root)


def find_portable_root(extracted: Path) -> Path:
    direct = extracted / "ChaosTracker"
    if (direct / APP_EXE).exists():
        return direct
    matches = [path.parent for path in extracted.rglob(APP_EXE)]
    if matches:
        return matches[0]
    raise RuntimeError("The portable update archive does not contain ChaosTracker.exe")


def remove_path(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def replace_portable_install(package: Path, install_dir: Path) -> None:
    install_dir = install_dir.resolve()
    current_exe = install_dir / APP_EXE
    if not current_exe.exists():
        raise RuntimeError("The current portable install could not be validated")
    extracted = Path(tempfile.mkdtemp(prefix="chaos-tracker-update-"))
    backup = install_dir.with_name(f"{install_dir.name}.update-backup-{int(time.time())}-{os.getpid()}")
    managed = (APP_EXE, UPDATER_EXE, "_internal")
    backup_entries: list[str] = []
    installed_entries: list[str] = []
    try:
        safe_extract_zip(package, extracted)
        source = find_portable_root(extracted).resolve()
        missing = [name for name in managed if not (source / name).exists()]
        if missing:
            raise RuntimeError("The portable update archive is incomplete")
        backup.mkdir(parents=True)
        rollback_failed = False
        try:
            for name in managed:
                target = install_dir / name
                if target.exists() or target.is_symlink():
                    shutil.move(str(target), str(backup / name))
                    backup_entries.append(name)
            for name in managed:
                shutil.move(str(source / name), str(install_dir / name))
                installed_entries.append(name)
        except Exception:
            for name in reversed(installed_entries):
                try:
                    remove_path(install_dir / name)
                except Exception:
                    rollback_failed = True
            for name in backup_entries:
                try:
                    remove_path(install_dir / name)
                    shutil.move(str(backup / name), str(install_dir / name))
                except Exception:
                    rollback_failed = True
            if rollback_failed:
                raise RuntimeError(f"Portable update failed and rollback may be incomplete. Backup kept at {backup}")
            raise
        shutil.rmtree(backup, ignore_errors=True)
    finally:
        shutil.rmtree(extracted, ignore_errors=True)
        if backup.exists() and not locals().get("rollback_failed", False):
            shutil.rmtree(backup, ignore_errors=True)


def close_remaining_app_processes() -> None:
    if os.name != "nt":
        return
    subprocess.run(
        ["taskkill", "/IM", APP_EXE, "/F"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    time.sleep(1.0)


def run_installer(package: Path, install_dir: Path) -> None:
    if os.name == "nt":
        command = f'"{package}" /S /D={install_dir}'
        result = subprocess.run(command, timeout=900)
    else:
        result = subprocess.run([str(package), "/S"], timeout=900)
    if result.returncode != 0:
        raise RuntimeError(f"The installer exited with code {result.returncode}")


def read_release_info(path: Path | None) -> dict:
    if not path:
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_update_success(data_dir: Path, release_info: dict, mode: str) -> None:
    payload = {
        **release_info,
        "mode": mode,
        "updated_at": utc_now(),
    }
    write_json(data_dir / "whats-new.json", payload)
    try:
        (data_dir / "update-failure.json").unlink(missing_ok=True)
    except OSError:
        pass


def write_update_failure(data_dir: Path, message: str, release_info: dict) -> None:
    payload = {
        "error": message,
        "version": release_info.get("version"),
        "failed_at": utc_now(),
    }
    try:
        write_json(data_dir / "update-failure.json", payload)
    except Exception:
        pass


def launch_app(exe_path: Path) -> None:
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen([str(exe_path)], cwd=str(exe_path.parent), close_fds=True, creationflags=creationflags)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Apply a Chaos Tracker update")
    parser.add_argument("--mode", choices=["installer", "portable"], required=True)
    parser.add_argument("--package", required=True)
    parser.add_argument("--install-dir", required=True)
    parser.add_argument("--exe", required=True)
    parser.add_argument("--pid", type=int, default=0)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--release-json")
    parser.add_argument("--sha256")
    parser.add_argument("--no-launch", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    data_dir = Path(args.data_dir).resolve()
    package = Path(args.package).resolve()
    install_dir = Path(args.install_dir).resolve()
    exe_path = Path(args.exe).resolve()
    release_info = read_release_info(Path(args.release_json).resolve() if args.release_json else None)
    version = release_info.get("version") or "the new version"
    try:
        log_line(data_dir, f"update started for {version} in {args.mode} mode")
        verify_package(package, args.sha256)
        wait_for_exit(args.pid)
        if not args.no_launch:
            close_remaining_app_processes()
        if args.mode == "installer":
            run_installer(package, install_dir)
        else:
            replace_portable_install(package, install_dir)
        if not exe_path.exists():
            raise RuntimeError("The updated Chaos Tracker executable was not found")
        write_update_success(data_dir, release_info, args.mode)
        try:
            package.unlink(missing_ok=True)
        except OSError:
            pass
        log_line(data_dir, f"update to {version} completed")
        if not args.no_launch:
            launch_app(exe_path)
        return 0
    except Exception as exc:
        message = str(exc)
        log_line(data_dir, f"update failed: {message}")
        write_update_failure(data_dir, message, release_info)
        if exe_path.exists() and not args.no_launch:
            try:
                launch_app(exe_path)
            except Exception:
                pass
        message_box("Chaos Tracker update failed", f"The update could not be installed.\n\n{message}", error=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
