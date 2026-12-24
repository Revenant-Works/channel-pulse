from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from version import APP_VERSION

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"


def find_makensis() -> str | None:
    configured = os.environ.get("MAKENSIS")
    if configured and Path(configured).exists():
        return configured
    found = shutil.which("makensis")
    if found:
        return found
    candidates = sorted((ROOT / "build_tools").glob("**/makensis.exe")) if (ROOT / "build_tools").exists() else []
    return str(candidates[0]) if candidates else None


def main() -> int:
    exe = DIST / "ChaosTracker" / "ChaosTracker.exe"
    if not exe.exists():
        print("Desktop build missing; running build_desktop.py first...")
        subprocess.run(["python", "build_desktop.py"], cwd=ROOT, check=True)

    makensis = find_makensis()
    if not makensis:
        raise SystemExit(
            "makensis.exe was not found. Install NSIS or place a portable copy under build_tools, "
            "or set MAKENSIS to its full path."
        )
    print(f"Compiling installer {APP_VERSION} with {makensis}...")
    subprocess.run([makensis, "/V2", f"/DAPP_VERSION={APP_VERSION}", "installer.nsi"], cwd=ROOT, check=True)
    output = DIST / "ChaosTrackerSetup.exe"
    if not output.exists():
        raise SystemExit(f"Installer was not created: {output}")
    print(f"Built {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
