#!/usr/bin/python3
"""Exercise the actual rootless Docker socket through the SSH remote adapter."""
from __future__ import annotations

import os

from localzet.containers import EngineError, RemoteEngine


def main() -> None:
    user = os.environ.get("LOCALZET_REMOTE_USER", "")
    port = int(os.environ.get("LOCALZET_REMOTE_PORT", "2222"))
    uid = os.getuid()
    if not user or uid <= 0:
        raise SystemExit("A non-root runner user is required for rootless SSH acceptance")
    endpoint = RemoteEngine(
        "127.0.0.1",
        user,
        port,
        f"/run/user/{uid}/docker.sock",
    )
    rows = endpoint.inventory()
    row = next((item for item in rows if item.name == "localzet-rootless-ci"), None)
    if row is None or row.state != "exited":
        raise EngineError("Expected the existing stopped rootless CI container")
    started = endpoint.action("start", row.id)
    if not any(item.id == row.id and item.state == "running" for item in started):
        raise EngineError("Remote rootless SSH did not start the selected container")
    stopped = endpoint.action("stop", row.id)
    if not any(item.id == row.id and item.state == "exited" for item in stopped):
        raise EngineError("Remote rootless SSH did not stop the selected container")
    print("PASS: pinned SSH reached the remote user's rootless Docker socket and completed start/stop")


if __name__ == "__main__":
    main()
