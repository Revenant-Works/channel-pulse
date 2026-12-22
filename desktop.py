from __future__ import annotations

import os
import socket
import threading
import time
import urllib.request

from app import created_app


def server_responds(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=0.7) as response:
            return response.status == 200
    except Exception:
        return False


def choose_port() -> tuple[int, bool]:
    configured = os.environ.get("TRACKER_PORT")
    if configured:
        port = int(configured)
        return port, not server_responds(port)

    default_port = 8795
    if server_responds(default_port):
        return default_port, False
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
    port, needs_server = choose_port()
    base_url = f"http://127.0.0.1:{port}"
    if needs_server:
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
