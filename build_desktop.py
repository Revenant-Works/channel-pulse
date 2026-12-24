from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"
APP_NAME = "ChaosTracker"


def main() -> int:
    try:
        import PyInstaller  # noqa: F401
        import webview  # noqa: F401
    except ImportError as exc:
        raise SystemExit(f"Missing build dependency: {exc.name}. Install with: pip install -r requirements-build.txt")

    # PyInstaller expects "source<os.pathsep>dest" for bundled data.
    add_static = f"static{os.pathsep}static"
    args = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--name",
        APP_NAME,
        "--icon",
        "assets/icon.ico",
        "--add-data",
        add_static,
        "--collect-all",
        "yt_dlp",
        "--collect-all",
        "webview",
        "desktop.py",
    ]
    print("Building desktop executable...")
    subprocess.run(args, cwd=ROOT, check=True)

    print("Building update helper...")
    updater_args = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--onefile",
        "--name",
        "ChaosTrackerUpdater",
        "--icon",
        "assets/icon.ico",
        "updater.py",
    ]
    subprocess.run(updater_args, cwd=ROOT, check=True)

    app_dir = DIST / APP_NAME
    exe = app_dir / f"{APP_NAME}.exe"
    if not exe.exists():
        raise SystemExit(f"Expected executable was not created: {exe}")
    updater_exe = DIST / "ChaosTrackerUpdater.exe"
    if not updater_exe.exists():
        raise SystemExit(f"Expected update helper was not created: {updater_exe}")
    shutil.copy2(updater_exe, app_dir / updater_exe.name)

    zip_path = DIST / f"{APP_NAME}-portable.zip"
    if zip_path.exists():
        zip_path.unlink()
    print("Creating portable zip...")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in app_dir.rglob("*"):
            if path.is_file():
                archive.write(path, path.relative_to(DIST))
    for spec_name in (f"{APP_NAME}.spec", "ChaosTrackerUpdater.spec"):
        spec = ROOT / spec_name
        if spec.exists():
            spec.unlink()
    print(f"Built {exe}")
    print(f"Built {zip_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
