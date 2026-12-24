from __future__ import annotations

import copy
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import database as db
from paths import app_root
from version import APP_VERSION, UPDATE_REPOSITORY

RELEASE_API_URL = f"https://api.github.com/repos/{UPDATE_REPOSITORY}/releases/latest"
RELEASE_PAGE_URL = f"https://github.com/{UPDATE_REPOSITORY}/releases/latest"
INSTALLER_ASSET = "ChaosTrackerSetup.exe"
PORTABLE_ASSET = "ChaosTracker-portable.zip"
UPDATER_EXE = "ChaosTrackerUpdater.exe"
ACTION_TOKEN = secrets.token_urlsafe(32)
STATE_LOCK = threading.Lock()
STATE = {
    "status": "idle",
    "error": None,
    "release": None,
    "checked_at": None,
    "download_path": None,
    "downloaded_bytes": 0,
    "total_bytes": 0,
    "sha256_verified": False,
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def version_key(value: str | None) -> tuple[int, ...]:
    if not value:
        return (0,)
    stable = str(value).strip().lstrip("vV").split("-", 1)[0]
    parts = []
    for piece in stable.split("."):
        match = re.match(r"\d+", piece)
        parts.append(int(match.group(0)) if match else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def summarize_release_notes(body: str | None, limit: int = 14) -> list[str]:
    lines = []
    in_code = False
    skip_section = False
    for raw in (body or "").splitlines():
        line = raw.strip()
        if line.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not line:
            continue
        heading = re.match(r"^#{1,4}\s+(.*)$", line)
        if heading:
            title = heading.group(1).strip()
            lowered = title.lower()
            skip_section = lowered in {"downloads", "windows x64 checksums", "checksums", "notes"}
            structural = lowered in {"added", "new", "changed", "changes", "fixed", "fixes", "improved", "improvements", "what changed", "highlights", "release notes"}
            if not skip_section and not structural:
                lines.append(title)
            continue
        if skip_section:
            continue
        line = re.sub(r"^[-*+]\s+", "", line)
        line = re.sub(r"^\d+[.)]\s+", "", line)
        line = re.sub(r"!\[[^]]*\]\([^)]*\)", "", line)
        line = re.sub(r"\[([^]]+)\]\([^)]*\)", r"\1", line)
        line = line.replace("**", "").replace("__", "").replace("`", "")
        line = re.sub(r"\s+", " ", line).strip(" -")
        if line and len(lines) < limit:
            lines.append(line[:220])
    return lines


def fetch_latest_release() -> dict:
    request = urllib.request.Request(
        RELEASE_API_URL,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "ChaosTracker-Updater",
        },
    )
    with urllib.request.urlopen(request, timeout=12) as response:
        payload = json.loads(response.read().decode("utf-8"))
    assets = {}
    for asset in payload.get("assets") or []:
        name = asset.get("name")
        if not name:
            continue
        assets[name] = {
            "name": name,
            "size": asset.get("size") or 0,
            "download_url": asset.get("browser_download_url"),
            "digest": asset.get("digest") or "",
        }
    body = payload.get("body") or ""
    tag = payload.get("tag_name") or ""
    return {
        "tag": tag,
        "version": tag.lstrip("vV"),
        "name": payload.get("name") or tag,
        "body": body,
        "notes_summary": summarize_release_notes(body),
        "html_url": payload.get("html_url") or RELEASE_PAGE_URL,
        "published_at": payload.get("published_at"),
        "assets": assets,
    }


def expected_sha256(asset: dict, release_body: str | None) -> str | None:
    digest = (asset.get("digest") or "").strip().lower()
    if digest.startswith("sha256:") and re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        return digest.split(":", 1)[1]
    name = re.escape(asset.get("name") or "")
    body = release_body or ""
    patterns = [
        rf"sha256\s+{name}\s*\r?\n([0-9a-fA-F]{{64}})",
        rf"{name}\s*[:\s]+([0-9a-fA-F]{{64}})",
    ]
    for pattern in patterns:
        match = re.search(pattern, body, re.IGNORECASE)
        if match:
            return match.group(1).lower()
    return None


def runtime_info() -> dict:
    frozen = bool(getattr(sys, "frozen", False))
    exe_path = Path(sys.executable).resolve() if frozen else None
    install_dir = exe_path.parent if exe_path else app_root().resolve()
    installed = bool(exe_path and (install_dir / "Uninstall.exe").exists())
    mode = "source"
    if frozen:
        mode = "installed" if installed else "portable"
    updater_path = install_dir / UPDATER_EXE if exe_path else None
    can_auto_update = bool(os.name == "nt" and frozen and updater_path and updater_path.exists())
    return {
        "frozen": frozen,
        "mode": mode,
        "exe_path": str(exe_path) if exe_path else None,
        "install_dir": str(install_dir),
        "updater_path": str(updater_path) if updater_path else None,
        "updater_present": bool(updater_path and updater_path.exists()),
        "can_auto_update": can_auto_update,
        "asset_name": INSTALLER_ASSET if mode == "installed" else PORTABLE_ASSET,
    }


def update_failure() -> dict | None:
    path = db.DATA_DIR / "update-failure.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def public_state(include_token: bool = True) -> dict:
    with STATE_LOCK:
        state = copy.deepcopy(STATE)
    download_path = state.pop("download_path", None)
    release = state.get("release") or {}
    info = runtime_info()
    latest_version = release.get("version")
    update_available = bool(latest_version and version_key(latest_version) > version_key(APP_VERSION))
    asset = (release.get("assets") or {}).get(info["asset_name"]) if release else None
    payload = {
        **state,
        "current_version": APP_VERSION,
        "latest_version": latest_version,
        "update_available": update_available,
        "release": release,
        "asset": asset,
        "runtime": info,
        "can_auto_update": bool(info["can_auto_update"] and update_available),
        "downloaded_file_present": bool(download_path and Path(download_path).exists()),
        "last_update_error": update_failure(),
        "release_page_url": RELEASE_PAGE_URL,
    }
    if include_token:
        payload["action_token"] = ACTION_TOKEN
    return payload


def set_state(**values) -> None:
    with STATE_LOCK:
        STATE.update(values)


def check_for_update() -> dict:
    release = fetch_latest_release()
    with STATE_LOCK:
        status = STATE.get("status")
    set_state(release=release, checked_at=utc_now(), error=None)
    if status not in {"downloading", "ready", "applying"}:
        set_state(status="idle")
    return public_state()


def valid_token(payload: dict) -> bool:
    return hmac.compare_digest(str((payload or {}).get("token") or ""), ACTION_TOKEN)


def start_download() -> dict:
    current = public_state()
    release = current.get("release")
    if not release:
        current = check_for_update()
        release = current.get("release")
    if not current.get("update_available"):
        raise ValueError("Chaos Tracker is already up to date")
    if not current.get("can_auto_update"):
        raise ValueError("Automatic updates are only available in the packaged Windows desktop app")
    asset = current.get("asset")
    if not asset or not asset.get("download_url"):
        raise ValueError("The latest release does not include the expected Windows download")
    expected = expected_sha256(asset, release.get("body"))
    if not expected:
        raise ValueError("The latest release does not include a SHA256 checksum, so the update was not downloaded")
    with STATE_LOCK:
        already_busy = STATE["status"] in {"downloading", "applying"}
        if not already_busy:
            STATE.update({
                "status": "downloading",
                "error": None,
                "downloaded_bytes": 0,
                "total_bytes": int(asset.get("size") or 0),
                "sha256_verified": False,
            })
    if already_busy:
        return public_state()
    thread = threading.Thread(target=download_worker, args=(release, asset, expected), daemon=True, name="update-download")
    thread.start()
    return public_state()


def download_worker(release: dict, asset: dict, expected: str) -> None:
    partial = None
    try:
        update_dir = db.DATA_DIR / "updates"
        update_dir.mkdir(parents=True, exist_ok=True)
        final = update_dir / asset["name"]
        partial = update_dir / (asset["name"] + ".part")
        request = urllib.request.Request(asset["download_url"], headers={"User-Agent": "ChaosTracker-Updater"})
        digest = hashlib.sha256()
        downloaded = 0
        with urllib.request.urlopen(request, timeout=30) as response, open(partial, "wb") as handle:
            length = int(response.headers.get("content-length") or asset.get("size") or 0)
            set_state(total_bytes=length)
            while True:
                chunk = response.read(1024 * 512)
                if not chunk:
                    break
                handle.write(chunk)
                digest.update(chunk)
                downloaded += len(chunk)
                set_state(downloaded_bytes=downloaded)
        actual = digest.hexdigest()
        if actual != expected.lower():
            raise ValueError("Downloaded update checksum did not match the release checksum")
        os.replace(partial, final)
        set_state(status="ready", download_path=str(final), sha256_verified=True, error=None, downloaded_bytes=downloaded)
    except Exception as exc:
        if partial:
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass
        set_state(status="error", error=str(exc))


def apply_update() -> dict:
    current = public_state()
    if current.get("status") != "ready":
        raise ValueError("Download the update before installing it")
    with db.connect() as conn:
        running_jobs = db.rows(conn, "SELECT id FROM sync_jobs WHERE status='running' LIMIT 1")
    if running_jobs:
        raise ValueError("Wait for the active sync job to finish before updating")
    with STATE_LOCK:
        download_path = STATE.get("download_path")
        release = copy.deepcopy(STATE.get("release"))
    if not download_path or not Path(download_path).exists():
        raise ValueError("The downloaded update file is missing")
    asset = current.get("asset") or {}
    expected = expected_sha256(asset, (release or {}).get("body"))
    if not expected or sha256_file(Path(download_path)) != expected:
        raise ValueError("The downloaded update failed checksum verification")
    info = runtime_info()
    if not info["can_auto_update"]:
        raise ValueError("The update helper is missing, so this copy cannot update itself")
    updater_source = Path(info["updater_path"])
    staging = db.DATA_DIR / "update-staging"
    staging.mkdir(parents=True, exist_ok=True)
    updater_copy = staging / UPDATER_EXE
    shutil.copy2(updater_source, updater_copy)
    release_info = {
        "version": release.get("version"),
        "name": release.get("name"),
        "body": release.get("body"),
        "notes_summary": release.get("notes_summary") or [],
        "html_url": release.get("html_url"),
        "published_at": release.get("published_at"),
        "previous_version": APP_VERSION,
    }
    release_json = staging / "release-info.json"
    release_json.write_text(json.dumps(release_info, indent=2), encoding="utf-8")
    args = [
        str(updater_copy),
        "--mode", "installer" if info["mode"] == "installed" else "portable",
        "--package", download_path,
        "--install-dir", info["install_dir"],
        "--exe", info["exe_path"],
        "--pid", str(os.getpid()),
        "--data-dir", str(db.DATA_DIR),
        "--release-json", str(release_json),
        "--sha256", expected,
    ]
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen(args, cwd=str(staging), close_fds=True, creationflags=creationflags)
    set_state(status="applying", error=None)
    threading.Timer(1.8, lambda: os._exit(0)).start()
    return public_state()


def whats_new_path() -> Path:
    return db.DATA_DIR / "whats-new.json"


def pending_whats_new() -> dict | None:
    try:
        return json.loads(whats_new_path().read_text(encoding="utf-8"))
    except Exception:
        return None


def dismiss_whats_new() -> None:
    try:
        whats_new_path().unlink(missing_ok=True)
    except OSError:
        pass
