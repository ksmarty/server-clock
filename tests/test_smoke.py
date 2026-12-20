#!/usr/bin/env python3
"""Smoke tests for the server-clock components (no hardware or Docker needed)."""

from __future__ import annotations

import datetime as dt
import http.server
import json
import os
import socketserver
import sys
import threading
import unittest
import urllib.parse
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import resolve_timezone  # noqa: E402
from collector import _docker_containers, evaluate_health, mock_snapshot, _short_uptime  # noqa: E402
from device import ClockError, UltraClock  # noqa: E402
from render import _down_services, encode_jpeg, fmt_time, normalize_time_format, render_pages  # noqa: E402


class MockClock(http.server.BaseHTTPRequestHandler):
    """Minimal SmallTV Ultra photo-album API for protocol tests."""

    state: dict = {}

    def log_message(self, *_args):  # silence test output
        pass

    def _send(self, code: int, body: bytes = b"", ctype: str = "text/plain"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        st = self.state
        if parsed.path == "/v.json":
            return self._send(200, json.dumps({"m": "SmallTV-Ultra", "v": "Ultra-V9.0.54"}).encode())
        if parsed.path == "/app.json":
            return self._send(200, json.dumps({"theme": st["theme"]}).encode())
        if parsed.path == "/album.json":
            return self._send(200, json.dumps({"autoplay": st["autoplay"], "i_i": st["i_i"]}).encode())
        if parsed.path.startswith("/image/"):
            name = parsed.path[len("/image/"):]
            if name in st["files"]:
                return self._send(200, st["files"][name], "image/jpeg")
            return self._send(404)
        if parsed.path == "/set":
            query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            st["sets"].append(parsed.query)
            if "theme" in query:
                st["theme"] = int(query["theme"][0])
            if "autoplay" in query:
                st["autoplay"] = int(query["autoplay"][0])
            if "i_i" in query:
                st["i_i"] = int(query["i_i"][0])
            if "img" in query:
                st["img"] = query["img"][0]
            return self._send(200, b"OK")
        return self._send(404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        if parsed.path == "/doUpload" and "dir=/image/" in parsed.query:
            boundary = body.split(b"\r\n", 1)[0][2:]
            head, rest = body.split(b"\r\n\r\n", 1)
            filename = head.split(b'filename="')[1].split(b'"')[0].decode()
            content = rest.rsplit(b"\r\n--" + boundary, 1)[0]
            self.state["files"][filename] = content
            return self._send(200, b"OK")
        return self._send(404)


class ClockProtocolTest(unittest.TestCase):
    def setUp(self):
        MockClock.state = {
            "theme": 1, "autoplay": 1, "i_i": 5, "img": None, "files": {}, "sets": [],
        }
        self.server = socketserver.TCPServer(("localhost", 0), MockClock)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.clock = UltraClock(f"http://localhost:{self.port}", timeout=5)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_push_and_restore(self):
        st = MockClock.state
        self.assertEqual(self.clock.info()["m"], "SmallTV-Ultra")
        original = self.clock.capture()
        self.assertEqual(original, {"theme": 1, "autoplay": 1, "i_i": 5})

        self.clock.prepare(original)
        self.assertEqual((st["theme"], st["autoplay"]), (3, 0))

        image = b"\xff\xd8fakejpeg\xff\xd9"
        self.clock.push(image)
        self.assertEqual(st["files"]["tokentv.jpg"], image)
        self.assertEqual(st["img"], "/image/tokentv.jpg")

        self.clock.restore(original)
        self.assertEqual((st["theme"], st["autoplay"], st["i_i"]), (1, 1, 5))

    def test_rejects_oversized_image(self):
        with self.assertRaises(ClockError):
            self.clock.push(b"x" * 60001)

    def test_missing_clock_raises(self):
        clock = UltraClock(f"http://localhost:{self.port}/nope", timeout=2)
        with self.assertRaises(ClockError):
            clock.capture()


class CollectorAndRenderTest(unittest.TestCase):
    def test_short_uptime(self):
        self.assertEqual(_short_uptime("Up 12 days (healthy)"), "Up 12d")
        self.assertEqual(_short_uptime("Up About an hour"), "Up 1h")
        self.assertEqual(_short_uptime("Up 47 hours"), "Up 47h")
        self.assertEqual(_short_uptime("Exited (137) 4 hours ago"), "exit 137")
        self.assertEqual(_short_uptime("Restarting (1) 2 seconds ago"), "restarting")

    def test_mock_snapshot_health(self):
        snap = mock_snapshot()
        self.assertEqual(snap["health"]["level"], "problem")
        self.assertTrue(any("monitor down" in i for i in snap["health"]["issues"]))

        snap["kuma"].update({"down": 0, "pending": 0})
        snap["kuma"]["monitors"] = [m for m in snap["kuma"]["monitors"] if m["state"] != "down"]
        snap["docker"]["containers"] = [c for c in snap["docker"]["containers"] if not c["bad"]]
        snap["disks"] = [d for d in snap["disks"] if d["pct"] < 80]
        snap["mem"]["pct"] = 40.0
        snap["temp"] = 45.0
        health = evaluate_health(snap)
        self.assertEqual(health["level"], "ok", health)

    def test_single_screen_fits_clock_limit(self):
        pages = render_pages(mock_snapshot())
        self.assertEqual(len(pages), 1)
        name, img = pages[0]
        self.assertEqual(name, "screen")
        self.assertEqual(img.size, (240, 240))
        data = encode_jpeg(img)
        self.assertLessEqual(len(data), 60000)
        self.assertTrue(data.startswith(b"\xff\xd8"))

    def test_timezone_resolution(self):
        tz = resolve_timezone("America/New_York")
        self.assertIsNotNone(tz)
        winter = dt.datetime(2026, 1, 15, 12, 30, tzinfo=dt.timezone.utc).astimezone(tz)
        summer = dt.datetime(2026, 7, 15, 12, 30, tzinfo=dt.timezone.utc).astimezone(tz)
        self.assertEqual(winter.strftime("%H:%M"), "07:30")
        self.assertEqual(summer.strftime("%H:%M"), "08:30")
        self.assertIsNone(resolve_timezone(""))
        self.assertIsNone(resolve_timezone(None))
        with self.assertRaises(ValueError):
            resolve_timezone("Not/A_Real_Zone")

    def test_time_format(self):
        self.assertEqual(normalize_time_format(None), "12h")
        self.assertEqual(normalize_time_format("12h"), "12h")
        self.assertEqual(normalize_time_format("24h"), "24h")
        self.assertEqual(normalize_time_format("24"), "24h")
        with self.assertRaises(ValueError):
            normalize_time_format("military")
        midnight = dt.datetime(2026, 1, 15, 0, 5)
        noon = dt.datetime(2026, 1, 15, 12, 5)
        afternoon = dt.datetime(2026, 1, 15, 13, 7)
        self.assertEqual(fmt_time(midnight), "12:05 AM")
        self.assertEqual(fmt_time(noon), "12:05 PM")
        self.assertEqual(fmt_time(afternoon), "1:07 PM")
        self.assertEqual(fmt_time(midnight, "24h"), "00:05")
        self.assertEqual(fmt_time(afternoon, "24h"), "13:07")

    def test_autostart_labeled_containers_are_ignored(self):
        containers = [
            {"Names": ["/plex"], "State": "running", "Status": "Up 2 days", "Labels": {}},
            {"Names": ["/stopped-by-label"], "State": "exited", "Status": "Exited (0) 1 hour ago",
             "Labels": {"autostart.enable": "true"}},
            {"Names": ["/stopped-by-image"], "State": "exited", "Status": "Exited (0) 1 hour ago",
             "ImageID": "sha256:abc", "Labels": {}},
            {"Names": ["/unhealthy-by-label"], "State": "running", "Status": "Up 1 day (unhealthy)",
             "Labels": {"autostart.enable": "TRUE"}},
        ]
        images = [{"Id": "sha256:abc", "Labels": {"autostart.enable": "true"}}]

        def fake_docker_get(_sock, path):
            if path == "/containers/json?all=1":
                return containers
            if path == "/images/json":
                return images
            raise AssertionError(path)

        with patch("collector._docker_get", side_effect=fake_docker_get):
            out, err = _docker_containers("/var/run/docker.sock")
        self.assertIsNone(err)
        by_name = {c["name"]: c for c in out}
        self.assertFalse(by_name["plex"]["ignored"])
        self.assertTrue(by_name["stopped-by-label"]["ignored"])
        self.assertTrue(by_name["stopped-by-image"]["ignored"])
        self.assertTrue(by_name["unhealthy-by-label"]["ignored"])

        snap = mock_snapshot()
        snap["kuma"].update({"down": 0, "pending": 0})
        snap["kuma"]["monitors"] = [m for m in snap["kuma"]["monitors"] if m["state"] != "down"]
        snap["docker"]["containers"] = out
        snap["disks"] = [d for d in snap["disks"] if d["pct"] < 80]
        snap["mem"]["pct"] = 40.0
        snap["temp"] = 45.0
        self.assertEqual(_down_services(snap), [])
        self.assertEqual(evaluate_health(snap)["level"], "ok")

    def test_only_down_services_are_listed(self):
        snap = mock_snapshot()
        names = [name for name, _ in _down_services(snap)]
        self.assertEqual(names, ["Overseerr", "Plex", "bazarr", "authentik-worker"])
        self.assertNotIn("Radarr", names)
        self.assertNotIn("plex", names)

        healthy = mock_snapshot()
        healthy["kuma"].update({"down": 0})
        healthy["kuma"]["monitors"] = [m for m in healthy["kuma"]["monitors"] if m["state"] != "down"]
        healthy["docker"]["containers"] = [c for c in healthy["docker"]["containers"] if not c["bad"]]
        self.assertEqual(_down_services(healthy), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
