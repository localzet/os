#!/usr/bin/env python3
"""Disposable loopback fixture for the Localzet Connect GTK smoke test."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path

TOKEN = "a" * 64
ROOT = Path(os.environ["XDG_DATA_HOME"]) / "Nectarlink"
ROOT.mkdir(parents=True, exist_ok=True)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if (self.path != "/v1/devices" or self.headers.get("Authorization") != f"Bearer {TOKEN}"
                or self.headers.get("Origin") is not None):
            body = b'{"ok":false,"error":"unauthorized"}'
            self.send_response(401)
        else:
            body = json.dumps({"ok": True, "devices": [{
                "id": "b" * 64,
                "name": "Pixel 9 Pro",
                "platform": "android",
                "online": True,
                "link": "lan",
                "battery": {"level": 84, "charging": False},
            }]}).encode()
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        print(fmt % args, flush=True)


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
server.daemon_threads = True
port = server.server_address[1]
token_file = ROOT / "api-token.json"
token_file.write_text(json.dumps({"port": port, "token": TOKEN}), encoding="utf-8")
token_file.chmod(0o600)
print(f"READY {port}", flush=True)
server.serve_forever()
