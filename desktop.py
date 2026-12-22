from __future__ import annotations

import json
import os
import socket
import threading
import time
import urllib.request

from app import created_app
from paths import data_dir


def status_payload(port: int) -> dict:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=0.7) as response:
            if response.status != 200:
                return {}
            return json.loads(response.read().decode("utf-8"))
    except Exception:
        return {}


def server_responds(port: int, require_desktop: bool = False) -> bool:
    payload = status_payload(port)
    if not payload.get("ok"):
        return False
    return bool(payload.get("desktop_instance")) if require_desktop else True


def runtime_path():
    return data_dir() / "desktop-runtime.json"


def write_runtime_port(port: int) -> None:
    try:
        path = runtime_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"port": port, "pid": os.getpid()}, indent=2), encoding="utf-8")
    except OSError:
        pass


def read_runtime_port() -> int | None:
    try:
        payload = json.loads(runtime_path().read_text(encoding="utf-8"))
        port = int(payload.get("port") or 0)
        return port if 0 < port < 65536 else None
    except Exception:
        return None


def choose_port() -> tuple[int, bool]:
    configured = os.environ.get("TRACKER_PORT")
    if configured:
        port = int(configured)
        return port, not server_responds(port)

    # Only reuse a server started for this data directory. A browser copy may
    # legitimately own the default port while using different data.
    running_port = read_runtime_port()
    if running_port and server_responds(running_port, require_desktop=True):
        return running_port, False

    default_port = 8795
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", default_port))
        return default_port, True
    except OSError:
        pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1]), True


def serve(port: int) -> None:
    created_app.run(host="127.0.0.1", port=port, debug=False, threaded=True, use_reloader=False)


def wait_for_server(url: str, timeout: float = 12) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if response.status == 200:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


def main() -> int:
    os.environ.setdefault("TRACKER_DESKTOP_INSTANCE", "1")
    port, needs_server = choose_port()
    base_url = f"http://127.0.0.1:{port}"
    if needs_server:
        write_runtime_port(port)
        server_thread = threading.Thread(target=serve, args=(port,), daemon=True, name="tracker-flask")
        server_thread.start()
    if not wait_for_server(base_url + "/api/status"):
        raise RuntimeError("The local Chaos Tracker server did not start")

    import webview

    webview.create_window(
        "Chaos Tracker",
        base_url + "/",
        width=1320,
        height=860,
        min_size=(980, 640),
        background_color="#070a12",
        text_select=True,
    )
    webview.start()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
