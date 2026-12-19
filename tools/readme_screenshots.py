#!/usr/bin/env python3
"""Regenerate the README screenshots in docs/screenshots/ (no hardware needed)."""

from __future__ import annotations

import copy
import datetime as dt
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from collector import evaluate_health, mock_snapshot  # noqa: E402
from render import render_pages  # noqa: E402

OUT_DIR = os.path.join(ROOT, "docs", "screenshots")
NOW = dt.datetime(2026, 1, 15, 14, 35)  # fixed so screenshots are reproducible
GIB = 1024 ** 3


def _container(name: str, state: str = "running", health: str | None = None,
               status_text: str = "Up 12 days", short: str = "Up 12d") -> dict:
    return {
        "name": name,
        "state": state,
        "health": health,
        "status_text": status_text,
        "short": short,
        "bad": state != "running" or health == "unhealthy",
        "warn": health == "starting" or state == "paused",
    }


def healthy_base() -> dict:
    snap = copy.deepcopy(mock_snapshot())
    snap["cpu_pct"] = 23.4
    snap["mem"].update(
        total=16 * GIB, used=int(6.4 * GIB), pct=40.0,
        swap_total=2 * GIB, swap_used=int(0.12 * GIB), swap_pct=6.0,
    )
    snap["temp"] = 47.0
    snap["disks"] = [
        {"mount": "/", "device": "/dev/mapper/ubuntu--vg-ubuntu--lv", "fstype": "ext4",
         "total": 200 * GIB, "used": int(126 * GIB), "free": int(65 * GIB), "pct": 66.0},
        {"mount": "/mnt/media", "device": "/dev/sdb1", "fstype": "ext4",
         "total": 4 * 1024 * GIB, "used": int(2.2 * 1024 * GIB), "free": int(1.8 * 1024 * GIB),
         "pct": 55.0},
        {"mount": "/boot", "device": "/dev/sda2", "fstype": "ext4",
         "total": 2 * GIB, "used": int(0.4 * GIB), "free": int(1.5 * GIB), "pct": 21.0},
    ]
    snap["docker"]["error"] = None
    snap["docker"]["containers"] = [
        _container("plex", health="healthy"),
        _container("sonarr", health="healthy", status_text="Up 9 days (healthy)", short="Up 9d"),
        _container("radarr", health="healthy", status_text="Up 9 days (healthy)", short="Up 9d"),
        _container("prowlarr", status_text="Up 5 days", short="Up 5d"),
        _container("overseerr", status_text="Up 3 days", short="Up 3d"),
        _container("bazarr", health="healthy", status_text="Up 2 days (healthy)", short="Up 2d"),
        _container("transmission", status_text="Up 2 days", short="Up 2d"),
        _container("mosquitto"),
    ]
    snap["kuma"].update(ok=True, error=None, up=16, down=0, pending=0, maintenance=0, unknown=0)
    snap["kuma"]["monitors"] = [
        {**m, "state": "up", "uptime": 100.0} for m in snap["kuma"]["monitors"]
    ]
    snap["health"] = evaluate_health(snap)
    return snap


def all_ok() -> dict:
    snap = healthy_base()
    assert snap["health"]["level"] == "ok", snap["health"]
    return snap


def warning() -> dict:
    snap = healthy_base()
    snap["disks"][1]["pct"] = 81.2
    snap["temp"] = 78.0
    snap["health"] = evaluate_health(snap)
    assert snap["health"]["level"] == "warn", snap["health"]
    return snap


def problem() -> dict:
    snap = healthy_base()
    snap["disks"][1]["pct"] = 92.0
    snap["mem"].update(total=16 * GIB, used=int(15.8 * GIB), pct=98.7)
    snap["temp"] = 87.0
    snap["health"] = evaluate_health(snap)
    assert snap["health"]["level"] == "problem", snap["health"]
    return snap


def services_down() -> dict:
    snap = copy.deepcopy(mock_snapshot())
    snap["health"] = evaluate_health(snap)
    assert snap["health"]["level"] == "problem", snap["health"]
    return snap


def offline() -> dict:
    snap = healthy_base()
    snap["kuma"] = {
        "ok": False, "error": "unreachable", "monitors": [],
        "up": 0, "down": 0, "pending": 0, "maintenance": 0, "unknown": 0,
    }
    snap["docker"] = {"error": "unreachable", "containers": []}
    snap["temp"] = None
    snap["mem"].update(swap_total=0, swap_used=0, swap_pct=0.0)
    snap["health"] = evaluate_health(snap)
    assert snap["health"]["level"] == "problem", snap["health"]
    return snap


def swap_fallback() -> dict:
    snap = healthy_base()
    snap["temp"] = None
    snap["mem"].update(swap_total=2 * GIB, swap_used=int(0.4 * GIB), swap_pct=20.0)
    snap["health"] = evaluate_health(snap)
    assert snap["health"]["level"] == "ok", snap["health"]
    return snap


def many_down() -> dict:
    snap = healthy_base()
    snap["docker"]["containers"][:5] = [
        _container("authentik-worker", state="exited", status_text="Exited (137) 4 hours ago", short="exit 137"),
        _container("immich-machine-learning", health="unhealthy", status_text="Up 2 hours (unhealthy)", short="Up 2h"),
        _container("homeassistant", state="exited", status_text="Exited (1) 12 minutes ago", short="exit 1"),
        _container("node-red", state="exited", status_text="Exited (137) 1 hour ago", short="exit 137"),
        _container("mosquitto", health="unhealthy", status_text="Up 3 days (unhealthy)", short="Up 3d"),
    ]
    snap["docker"]["containers"][5:5] = [
        _container(f"worker-{i}", state="exited", status_text="Exited (1) 5 minutes ago", short="exit 1")
        for i in range(1, 5)
    ]
    snap["health"] = evaluate_health(snap)
    assert snap["health"]["level"] == "problem", snap["health"]
    return snap


def no_sensors() -> dict:
    snap = healthy_base()
    snap["temp"] = None
    snap["mem"].update(swap_total=0, swap_used=0, swap_pct=0.0)
    snap["health"] = evaluate_health(snap)
    assert snap["health"]["level"] == "ok", snap["health"]
    return snap


STATES = [
    ("all-ok", all_ok),
    ("warning", warning),
    ("problem", problem),
    ("services-down", services_down),
    ("offline", offline),
    ("many-down", many_down),
    ("swap-fallback", swap_fallback),
    ("no-sensors", no_sensors),
]


def main() -> int:
    os.makedirs(OUT_DIR, exist_ok=True)
    for name, build in STATES:
        snap = build()
        _, img = render_pages(snap, NOW, "12h")[0]
        path = os.path.join(OUT_DIR, f"{name}.png")
        img.save(path, optimize=True)
        print(f"{path} ({os.path.getsize(path)} bytes, health={snap['health']['level']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
