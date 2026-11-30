import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from localzet import nectarlink_status as status

TOKEN = "a" * 64
DEVICE = {
    "id": "b" * 64,
    "name": "Pixel 9 Pro",
    "platform": "android",
    "online": True,
    "link": "lan",
    "battery": {"level": 84, "charging": False},
}


class Response:
    def __init__(self, body, code=200, headers=None):
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.status = code
        self.headers = headers or {"Content-Length": str(len(self.body))}

    def getheader(self, name):
        return self.headers.get(name)

    def read(self, size=-1):
        return self.body if size < 0 else self.body[:size]


class Connection:
    instances = []
    response = Response({"ok": True, "devices": [DEVICE]})

    def __init__(self, host, port, timeout):
        self.host, self.port, self.timeout = host, port, timeout
        self.request_args = None
        self.closed = False
        self.__class__.instances.append(self)

    def request(self, method, path, headers):
        self.request_args = (method, path, headers)

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


class NectarLinkStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.path = status.token_file_path(self.root)
        self.path.parent.mkdir(parents=True)
        self.write_token()
        Connection.instances.clear()
        Connection.response = Response({"ok": True, "devices": [DEVICE]})

    def tearDown(self):
        self.temp.cleanup()

    def write_token(self, *, port=53320, token=TOKEN, mode=0o600):
        self.path.write_text(json.dumps({"port": port, "token": token}), encoding="utf-8")
        self.path.chmod(mode)

    def test_upstream_linux_token_path(self):
        self.assertEqual(status.token_file_path(self.root), self.root / "Nectarlink" / "api-token.json")

    def test_missing_token_means_explicit_opt_in_is_off(self):
        self.path.unlink()
        with patch.object(status.http.client, "HTTPConnection", side_effect=AssertionError("network call")):
            result = status.read_snapshot(self.root)
        self.assertEqual(result.state, "disabled")
        self.assertEqual(result.devices, ())

    def test_reads_only_private_regular_owner_file(self):
        self.path.chmod(0o644)
        self.assertEqual(status.read_snapshot(self.root).state, "error")
        self.write_token()
        link = self.path.with_name("token-link")
        link.symlink_to(self.path)
        with patch.object(status, "token_file_path", return_value=link):
            self.assertEqual(status.read_snapshot(self.root).state, "error")

    def test_rejects_malformed_and_oversized_token(self):
        self.write_token(port=0)
        self.assertEqual(status.read_snapshot(self.root).state, "error")
        self.write_token(port=80)
        self.assertEqual(status.read_snapshot(self.root).state, "error")
        self.write_token(token="short")
        self.assertEqual(status.read_snapshot(self.root).state, "error")
        self.path.write_text("x" * (status.MAX_TOKEN_FILE + 1), encoding="utf-8")
        self.path.chmod(0o600)
        self.assertEqual(status.read_snapshot(self.root).state, "error")

    def test_uses_only_fixed_loopback_read_only_endpoint_and_bearer(self):
        with patch.object(status.http.client, "HTTPConnection", Connection):
            result = status.read_snapshot(self.root)
        self.assertEqual(result.state, "ready")
        connection = Connection.instances[-1]
        self.assertEqual((connection.host, connection.port), ("127.0.0.1", 53320))
        self.assertEqual(connection.timeout, 1.5)
        method, path, headers = connection.request_args
        self.assertEqual((method, path), ("GET", "/v1/devices"))
        self.assertEqual(headers["Authorization"], "Bearer " + TOKEN)
        self.assertNotIn("Origin", headers)
        self.assertTrue(connection.closed)

    def test_parses_online_battery_and_offline_devices(self):
        offline = {"id": "c" * 64, "name": "Tablet", "platform": "android",
                   "online": False, "link": "offline", "battery": None}
        Connection.response = Response({"ok": True, "devices": [DEVICE, offline]})
        with patch.object(status.http.client, "HTTPConnection", Connection):
            result = status.read_snapshot(self.root)
        self.assertEqual(result.state, "ready")
        self.assertEqual(len(result.devices), 2)
        self.assertEqual(result.devices[0].battery_level, 84)
        self.assertFalse(result.devices[0].charging)
        self.assertFalse(result.devices[1].online)
        self.assertIsNone(result.devices[1].battery_level)

    def test_rejects_unauthorized_and_non_200_responses(self):
        for code, expected in ((401, "unauthorized"), (403, "unauthorized"), (500, "unavailable")):
            Connection.response = Response({}, code=code)
            with patch.object(status.http.client, "HTTPConnection", Connection):
                self.assertEqual(status.read_snapshot(self.root).state, expected)

    def test_rejects_oversized_or_invalid_api_payloads(self):
        Connection.response = Response(b"x" * (status.MAX_RESPONSE + 1))
        with patch.object(status.http.client, "HTTPConnection", Connection):
            self.assertEqual(status.read_snapshot(self.root).state, "error")
        Connection.response = Response({"ok": True, "devices": [{**DEVICE, "battery": {"level": 101, "charging": False}}]})
        with patch.object(status.http.client, "HTTPConnection", Connection):
            self.assertEqual(status.read_snapshot(self.root).state, "error")
        Connection.response = Response({"ok": True, "devices": [DEVICE] * (status.MAX_DEVICES + 1)})
        with patch.object(status.http.client, "HTTPConnection", Connection):
            self.assertEqual(status.read_snapshot(self.root).state, "error")

    def test_connection_failure_is_not_reported_as_offline_device(self):
        with patch.object(status.http.client, "HTTPConnection", side_effect=OSError("refused")):
            result = status.read_snapshot(self.root)
        self.assertEqual(result.state, "unreachable")
        self.assertEqual(result.devices, ())


if __name__ == "__main__":
    unittest.main()
