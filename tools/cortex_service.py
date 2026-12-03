#!/usr/bin/env python3
"""CORTEX inference service over a tiny JSON-lines TCP protocol.

Run it with the CORTEX venv (torch), never with the ROS Python:

    cortex/.venv/bin/python tools/cortex_service.py --port 8765

    $ nc 127.0.0.1 8765
    {"text": "ve a la cocina", "prev": null}
    {"contract_version": ...}

Keeping the model in its own process is deliberate: the ROS layer only sees the
contract, exactly like the final embedded deployment.
"""

from __future__ import annotations

import argparse
import json
import socketserver
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORTEX_DIR = ROOT / "cortex"
sys.path.insert(0, str(CORTEX_DIR))

from cortex_model import Cortex  # noqa: E402


class Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        for raw in self.rfile:
            started = time.perf_counter()
            try:
                request = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._reply({"error": f"invalid JSON: {exc}"})
                continue
            if not isinstance(request, dict):
                self._reply({"error": "request must be a JSON object"})
                continue
            if request.get("ping"):
                self._reply({"ok": True, "model": str(Handler.cortex.run_dir)})
                continue
            text = str(request.get("text", "")).strip()
            if not text:
                self._reply({"error": "empty text"})
                continue
            # contract.json declares max_tokens=32. A long text used to be
            # silently truncated from the left, dropping the verb.
            if len(text) > 512:
                self._reply({"error": "text too long (max 512 characters)"})
                continue
            try:
                contract = Handler.cortex.parse(text, prev=request.get("prev"))
            except Exception as exc:  # noqa: BLE001 - report, keep serving
                self._reply({"error": f"{type(exc).__name__}: {exc}"})
                continue
            contract["_latency_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
            self._reply(contract)

    def _reply(self, payload: dict) -> None:
        self.wfile.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        self.wfile.flush()


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--run-dir", default=None)
    parser.add_argument("--site", default=None)
    parser.add_argument("--threads", type=int, default=2)
    args = parser.parse_args()

    print(f"loading CORTEX from {args.run_dir or 'runs/cortex-v4-lite'} ...", flush=True)
    Handler.cortex = Cortex(run_dir=args.run_dir, site_path=args.site, threads=args.threads)
    print(
        f"CORTEX ready: {args.host}:{args.port} "
        f"({Handler.cortex.run_dir}, {len(Handler.cortex.vocab_index)} tokens)",
        flush=True,
    )
    with Server((args.host, args.port), Handler) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
