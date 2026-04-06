#!/usr/bin/env python3
from __future__ import annotations

import argparse
import socket
import sys
import threading
import webbrowser
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from webui.app import DEFAULT_HOST, DEFAULT_PORT, create_app


PORT_SCAN_LIMIT = 20


class WebUiLauncher:
    def __init__(self, host: str, port: int, open_browser: bool):
        self.host = host
        self.requested_port = port
        self.port = self._pick_port(port)
        self.open_browser = open_browser
        self.app = create_app()
        self.app.config["LAST30DAYS_PORT"] = self.port

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/"

    def run(self) -> int:
        try:
            if self.open_browser:
                threading.Timer(1.0, self._open_browser).start()

            if self.port != self.requested_port:
                print(
                    f"[last30days] Port {self.requested_port} is busy. Falling back to {self.port}."
                )
            print(f"[last30days] Web UI running at {self.url}")
            self.app.run(
                host=self.host,
                port=self.port,
                debug=False,
                use_reloader=False,
                threaded=True,
            )
            return 0
        except Exception as exc:
            print(f"[last30days] Failed to start Web UI: {exc}", file=sys.stderr)
            return 1

    def _open_browser(self) -> None:
        try:
            webbrowser.open(self.url)
        except Exception as exc:
            print(f"[last30days] Browser open skipped: {exc}", file=sys.stderr)

    def _pick_port(self, preferred_port: int) -> int:
        for offset in range(PORT_SCAN_LIMIT):
            candidate_port = preferred_port + offset
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                try:
                    sock.bind((self.host, candidate_port))
                except OSError:
                    continue
                return candidate_port
        raise RuntimeError(
            f"Could not find a free port in range {preferred_port}-{preferred_port + PORT_SCAN_LIMIT - 1}"
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the local last30days Flask web UI.")
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"Host to bind. Default: {DEFAULT_HOST}")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Port to bind. Default: {DEFAULT_PORT}")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open the browser.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    launcher = WebUiLauncher(host=args.host, port=args.port, open_browser=not args.no_browser)
    return launcher.run()


if __name__ == "__main__":
    raise SystemExit(main())