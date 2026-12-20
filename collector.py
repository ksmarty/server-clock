"""Collect server diagnostics for the clock display.

Designed to run in a container where the host root filesystem is mounted
read-only at HOST_ROOT (default /host) and the Docker socket is available.
Falls back gracefully: a failing source yields an ``errors`` entry instead of
crashing the whole snapshot.
"""

from __future__ import annotations

import glob
import http.client
import json
import os
import re
import socket
import time
import urllib.parse
import urllib.request
from typing import Any

FS_TYPES = {
    "ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "zfs_member", "vfat",
    "exfat", "fuseblk", "ntfs", "ntfs3", "f2fs", "jfs", "reiserfs", "ufs",
    "hfs", "hfsplus", "apfs", "cifs", "smb3", "nfs", "nfs4",
}
SKIP_MOUNT_PREFIXES = ("/snap", "/proc", "/sys", "/dev", "/run", "/var/lib/docker")
VIRTUAL_NET_PREFIXES = ("lo", "docker", "veth", "br-", "virbr", "tun", "tap", "wg")
DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _read(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _unescape_mount(path: str) -> str:
    return (
        path.replace("\\040", " ")
        .replace("\\011", "\t")
        .replace("\\012", "\n")
        .replace("\\134", "\\")
    )


class UnixHTTPConnection(http.client.HTTPConnection):
    """HTTP connection over a Unix domain socket (Docker Engine API)."""

    def __init__(self, socket_path: str, timeout: float = 4.0):
        super().__init__("localhost", timeout=timeout)
        self.socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self.socket_path)
        self.sock = sock


def _docker_get(sock_path: str, path: str) -> Any:
    conn = UnixHTTPConnection(sock_path)
    try:
        conn.request("GET", path, headers={"Host": "localhost"})
        resp = conn.getresponse()
        body = resp.read()
        if resp.status >= 400:
            raise RuntimeError(f"Docker API {path} -> HTTP {resp.status}: {body[:120]!r}")
        return json.loads(body.decode("utf-8"))
    finally:
        conn.close()


def _short_uptime(status: str) -> str:
    if status.startswith("Up"):
        m = re.match(r"Up\s+(?:About\s+an?\s+)?(.*?)(?:\s*\((?:healthy|unhealthy|health.*)\))?$", status)
        if m:
            text = m.group(1).strip()
            # "3 days" -> "3d", "About an hour" was handled, "Less than a second"
            units = {
                "second": "s", "seconds": "s", "minute": "m", "minutes": "m",
                "hour": "h", "hours": "h", "day": "d", "days": "d",
                "week": "w", "weeks": "w", "month": "mo", "months": "mo",
            }
            parts = text.split()
            if len(parts) >= 2 and parts[1].lower().rstrip("s") in {k.rstrip("s") for k in units}:
                num, unit = parts[0], parts[1].lower()
                suffix = units.get(unit) or units.get(unit + "s") or unit[:1]
                return f"Up {num}{suffix}"
            if len(parts) == 1 and parts[0].lower() in units:
                return f"Up 1{units[parts[0].lower()]}"
            if "Less than a second" in text:
                return "Up <1s"
            return f"Up {text}"
    m = re.match(r"Exited \((\d+)\)", status)
    if m:
        return f"exit {m.group(1)}"
    if status.startswith("Restarting"):
        return "restarting"
    return status[:14]


def _label_is_true(labels: Any, key: str) -> bool:
    if not isinstance(labels, dict):
        return False
    return str(labels.get(key, "")).strip().lower() == "true"


def _docker_containers(sock_path: str) -> tuple[list[dict], str | None]:
    try:
        data = _docker_get(sock_path, "/containers/json?all=1")
    except Exception as exc:  # noqa: BLE001 - surfaced on display
        return [], str(exc)[:80]

    # The autostart.enable label may be set on the container (Compose labels)
    # or on the image itself; read image labels once so either form is honored.
    image_labels: dict[str, Any] = {}
    if data:
        try:
            for img in _docker_get(sock_path, "/images/json") or []:
                if isinstance(img, dict) and img.get("Id"):
                    image_labels[img["Id"]] = img.get("Labels") or {}
        except Exception:  # noqa: BLE001 - container labels still work
            image_labels = {}

    out = []
    for c in data:
        names = c.get("Names") or ["?"]
        status_text = c.get("Status") or ""
        state = c.get("State") or "unknown"
        health = None
        if "(healthy)" in status_text:
            health = "healthy"
        elif "(unhealthy)" in status_text:
            health = "unhealthy"
        elif "(health: starting)" in status_text:
            health = "starting"
        ignored = (
            _label_is_true(c.get("Labels"), "autostart.enable")
            or _label_is_true(image_labels.get(c.get("ImageID")), "autostart.enable")
        )
        out.append({
            "name": names[0].lstrip("/"),
            "state": state,
            "health": health,
            "status_text": status_text,
            "short": _short_uptime(status_text),
            "bad": state not in ("running",) or health == "unhealthy",
            "warn": health == "starting" or state == "paused",
            "ignored": ignored,
        })
    # problems first, then running, then the rest; alphabetical within groups
    def key(c: dict) -> tuple:
        if c["bad"]:
            g = 0
        elif c["warn"]:
            g = 1
        elif c["state"] == "running":
            g = 2
        else:
            g = 3
        return (g, c["name"].lower())
    out.sort(key=key)
    return out, None


def _kuma(base_url: str, slug: str) -> dict:
    base = base_url.rstrip("/")
    result: dict[str, Any] = {
        "ok": False, "error": None, "monitors": [],
        "up": 0, "down": 0, "pending": 0, "maintenance": 0, "unknown": 0,
    }
    try:
        with DIRECT_OPENER.open(f"{base}/api/status-page/{urllib.parse.quote(slug)}", timeout=5) as r:
            page = json.load(r)
        with DIRECT_OPENER.open(f"{base}/api/status-page/heartbeat/{urllib.parse.quote(slug)}", timeout=5) as r:
            hb = json.load(r)
    except Exception as exc:  # noqa: BLE001
        result["error"] = str(exc)[:80]
        return result

    heartbeats = hb.get("heartbeatList") or {}
    uptimes = hb.get("uptimeList") or {}
    seen: set[str] = set()
    for group in page.get("publicGroupList") or []:
        for mon in group.get("monitorList") or []:
            mid = str(mon.get("id"))
            if mid in seen:
                continue
            seen.add(mid)
            beats = heartbeats.get(mid) or heartbeats.get(mon.get("id")) or []
            status = beats[-1].get("status") if beats else None
            # Uptime Kuma status codes: 0=DOWN 1=UP 2=PENDING 3=MAINTENANCE
            if status == 1:
                result["up"] += 1
                state = "up"
            elif status == 0:
                result["down"] += 1
                state = "down"
            elif status == 2:
                result["pending"] += 1
                state = "pending"
            elif status == 3:
                result["maintenance"] += 1
                state = "maintenance"
            else:
                result["unknown"] += 1
                state = "unknown"
            uptime = uptimes.get(f"{mid}_24")
            result["monitors"].append({
                "id": mid,
                "name": mon.get("name") or f"#{mid}",
                "state": state,
                "uptime": float(uptime) * 100 if uptime is not None else None,
            })
    # sort: down, pending, unknown, maintenance, up; preserve alpha within groups
    order = {"down": 0, "pending": 1, "unknown": 2, "maintenance": 3, "up": 4}
    result["monitors"].sort(key=lambda m: (order.get(m["state"], 9), m["name"].lower()))
    result["ok"] = True
    return result


class Collector:
    def __init__(self, host_root: str = "/host", docker_sock: str = "/var/run/docker.sock",
                 kuma_url: str = "http://localhost:3001", kuma_page: str = "main"):
        self.host_root = host_root.rstrip("/") or "/"
        self.docker_sock = docker_sock
        self.kuma_url = kuma_url
        self.kuma_page = kuma_page
        self._prev_cpu: tuple[float, float] | None = None
        self._prev_net: tuple[float, float, float] | None = None
        self._cores = self._read_cores()

    # -- host helpers -----------------------------------------------------
    def _hp(self, rel: str) -> str:
        return os.path.join(self.host_root, rel.lstrip("/"))

    def _read_cores(self) -> int:
        try:
            text = _read(self._hp("proc/cpuinfo"))
            n = sum(1 for line in text.splitlines() if line.lower().startswith("processor"))
            if n:
                return n
        except OSError:
            pass
        return os.cpu_count() or 1

    def _hostname(self) -> str:
        for rel in ("etc/hostname", "proc/sys/kernel/hostname"):
            try:
                name = _read(self._hp(rel)).strip().splitlines()[0].strip()
                if name:
                    return name
            except (OSError, IndexError):
                continue
        return socket.gethostname() or "server"

    def _uptime(self) -> float:
        try:
            return float(_read(self._hp("proc/uptime")).split()[0])
        except (OSError, ValueError, IndexError):
            return 0.0

    def _loadavg(self) -> tuple[float, float, float]:
        try:
            parts = _read(self._hp("proc/loadavg")).split()
            return float(parts[0]), float(parts[1]), float(parts[2])
        except (OSError, ValueError, IndexError):
            return 0.0, 0.0, 0.0

    def _cpu_pct(self) -> float | None:
        try:
            line = _read(self._hp("proc/stat")).splitlines()[0]
            vals = [float(x) for x in line.split()[1:]]
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0.0)
            total = sum(vals)
        except (OSError, ValueError, IndexError):
            return None
        prev = self._prev_cpu
        self._prev_cpu = (total, idle)
        if not prev:
            return None
        dt = total - prev[0]
        di = idle - prev[1]
        if dt <= 0:
            return 0.0
        return max(0.0, min(100.0, (1.0 - di / dt) * 100.0))

    def _mem(self) -> dict:
        info: dict[str, int] = {}
        try:
            for line in _read(self._hp("proc/meminfo")).splitlines():
                if ":" not in line:
                    continue
                k, v = line.split(":", 1)
                parts = v.strip().split()
                if parts:
                    info[k] = int(parts[0]) * 1024
        except (OSError, ValueError):
            pass
        total = info.get("MemTotal", 0)
        avail = info.get("MemAvailable", info.get("MemFree", 0))
        swap_total = info.get("SwapTotal", 0)
        swap_free = info.get("SwapFree", 0)
        return {
            "total": total,
            "used": max(0, total - avail),
            "pct": (total - avail) / total * 100 if total else 0.0,
            "swap_total": swap_total,
            "swap_used": max(0, swap_total - swap_free),
            "swap_pct": (swap_total - swap_free) / swap_total * 100 if swap_total else 0.0,
        }

    def _temp(self) -> float | None:
        candidates: list[tuple[int, float]] = []
        for zone in sorted(glob.glob(self._hp("sys/class/thermal/thermal_zone*"))):
            try:
                raw = _read(os.path.join(zone, "temp")).strip()
                val = float(raw)
                if val > 1000:
                    val /= 1000.0
                # sensors report millicelsius on this path
                if val > 200:
                    val /= 1000.0
                typ = ""
                try:
                    typ = _read(os.path.join(zone, "type")).strip().lower()
                except OSError:
                    pass
                if 5 <= val <= 120:
                    prio = 0 if any(k in typ for k in ("cpu", "core", "pkg", "x86", "soc", "k10")) else 1
                    candidates.append((prio, val))
            except (OSError, ValueError):
                continue
        for hw in sorted(glob.glob(self._hp("sys/class/hwmon/hwmon*"))):
            try:
                name = _read(os.path.join(hw, "name")).strip().lower()
            except OSError:
                name = ""
            if not any(k in name for k in ("coretemp", "k10temp", "zenpower", "cpu", "acpitz", "it87", "nct")):
                continue
            for f in sorted(glob.glob(os.path.join(hw, "temp*_input"))):
                try:
                    val = float(_read(f).strip()) / 1000.0
                    if 5 <= val <= 120:
                        candidates.append((0, val))
                except (OSError, ValueError):
                    continue
        if not candidates:
            return None
        candidates.sort(key=lambda c: (c[0], -c[1]))
        return round(candidates[0][1], 1)

    def _net(self) -> tuple[float, float]:
        try:
            lines = _read(self._hp("proc/net/dev")).splitlines()[2:]
        except OSError:
            return 0.0, 0.0
        rx = tx = 0.0
        for line in lines:
            if ":" not in line:
                continue
            name, rest = line.split(":", 1)
            name = name.strip()
            if any(name.startswith(p) for p in VIRTUAL_NET_PREFIXES):
                continue
            parts = rest.split()
            if len(parts) < 9:
                continue
            rx += float(parts[0])
            tx += float(parts[8])
        now = time.monotonic()
        prev = self._prev_net
        self._prev_net = (now, rx, tx)
        if not prev:
            return 0.0, 0.0
        dt = now - prev[0]
        if dt <= 0:
            return 0.0, 0.0
        return max(0.0, (rx - prev[1]) / dt), max(0.0, (tx - prev[2]) / dt)

    def _disks(self) -> tuple[list[dict], str | None]:
        try:
            lines = _read(self._hp("proc/mounts")).splitlines()
        except OSError as exc:
            return [], f"mounts: {exc}"
        found: dict[tuple[str, int], dict] = {}
        seen_mounts: set[str] = set()
        for line in lines:
            parts = line.split()
            if len(parts) < 4:
                continue
            device, mp, fstype, opts = parts[0], _unescape_mount(parts[1]), parts[2], parts[3]
            if fstype not in FS_TYPES:
                continue
            if mp in seen_mounts or any(mp == p or mp.startswith(p + "/") for p in SKIP_MOUNT_PREFIXES):
                continue
            if "ro" in opts.split(",") and fstype in ("vfat", "ext4") and mp == "/boot/efi":
                pass  # still show boot partitions
            host_path = self._hp("/") if mp == "/" else self._hp(mp)
            try:
                st = os.statvfs(host_path)
            except OSError:
                continue
            total = st.f_blocks * st.f_frsize
            if total <= 0:
                continue
            free = st.f_bavail * st.f_frsize
            used = max(0, total - st.f_bfree * st.f_frsize)
            pct = used / total * 100 if total else 0.0
            seen_mounts.add(mp)
            entry = {
                "mount": mp, "device": device, "fstype": fstype,
                "total": total, "used": used, "free": free, "pct": pct,
            }
            # same block device at several mountpoints -> keep the shortest path
            key = (device, total)
            if key not in found or len(mp) < len(found[key]["mount"]):
                found[key] = entry
        # drop tiny pseudo-ish bind mounts (keep real small /boot partitions > 50MB)
        disks = [d for d in found.values() if d["total"] >= 50 * 1024**2]
        disks.sort(key=lambda d: (-d["pct"], d["mount"]))
        return disks, None

    # -- public -----------------------------------------------------------
    def collect(self) -> dict:
        errors: list[str] = []
        disks, derr = self._disks()
        if derr:
            errors.append(derr)
        containers, cerr = _docker_containers(self.docker_sock)
        if cerr:
            errors.append(f"docker: {cerr}")
        kuma = _kuma(self.kuma_url, self.kuma_page)
        if kuma.get("error"):
            errors.append(f"kuma: {kuma['error']}")
        cpu = self._cpu_pct()
        net_rx, net_tx = self._net()
        mem = self._mem()
        load = self._loadavg()
        snap = {
            "time": time.time(),
            "hostname": self._hostname(),
            "uptime": self._uptime(),
            "cores": self._cores,
            "cpu_pct": cpu,
            "load": load,
            "mem": mem,
            "temp": self._temp(),
            "net_rx": net_rx,
            "net_tx": net_tx,
            "disks": disks,
            "docker": {"containers": containers, "error": cerr},
            "kuma": kuma,
            "errors": errors,
        }
        snap["health"] = evaluate_health(snap)
        return snap


def disk_warn_pct(disks: list[dict]) -> tuple[float, str | None]:
    if not disks:
        return 0.0, None
    worst = max(disks, key=lambda d: d["pct"])
    return worst["pct"], worst["mount"]


def evaluate_health(snap: dict) -> dict:
    """Return {'level': ok|warn|problem, 'issues': [...], 'warnings': [...]}."""
    issues: list[str] = []
    warnings: list[str] = []
    kuma = snap["kuma"]
    if not kuma["ok"]:
        issues.append("Kuma offline")
    else:
        if kuma["down"]:
            issues.append(f"{kuma['down']} monitor down")
        if kuma["pending"]:
            warnings.append(f"{kuma['pending']} monitor pending")
    docker = snap["docker"]
    if docker["error"]:
        issues.append("Docker offline")
    else:
        tracked = [c for c in docker["containers"] if not c.get("ignored")]
        down = [c for c in tracked if c["state"] != "running"]
        unhealthy = [c for c in tracked if c["health"] == "unhealthy"]
        if down:
            issues.append(f"{len(down)} container down")
        if unhealthy:
            issues.append(f"{len(unhealthy)} unhealthy")
    worst_disk, worst_mount = disk_warn_pct(snap["disks"])
    if worst_disk >= 90:
        issues.append(f"disk {worst_disk:.0f}% on {worst_mount}")
    elif worst_disk >= 80:
        warnings.append(f"disk {worst_disk:.0f}% on {worst_mount}")
    mem = snap["mem"]
    if mem["pct"] >= 98:
        issues.append(f"mem {mem['pct']:.0f}%")
    elif mem["pct"] >= 95:
        warnings.append(f"mem {mem['pct']:.0f}%")
    temp = snap.get("temp")
    if temp is not None:
        if temp >= 85:
            issues.append(f"temp {temp:.0f}C")
        elif temp >= 75:
            warnings.append(f"temp {temp:.0f}C")
    if issues:
        level = "problem"
    elif warnings:
        level = "warn"
    else:
        level = "ok"
    return {"level": level, "issues": issues, "warnings": warnings}


def mock_snapshot() -> dict:
    """Synthetic snapshot used for local previews/tests."""
    now = time.time()
    snap = {
        "time": now,
        "hostname": "mediaserver",
        "uptime": 12 * 86400 + 4 * 3600 + 51 * 60,
        "cores": 8,
        "cpu_pct": 23.4,
        "load": (0.62, 0.48, 0.41),
        "mem": {
            "total": 16 * 1024**3, "used": int(6.4 * 1024**3), "pct": 40.0,
            "swap_total": 2 * 1024**3, "swap_used": int(0.12 * 1024**3), "swap_pct": 6.0,
        },
        "temp": 47.0,
        "net_rx": 1.4 * 1024**2, "net_tx": 320 * 1024,
        "disks": [
            {"mount": "/", "device": "/dev/mapper/ubuntu--vg-ubuntu--lv", "fstype": "ext4",
             "total": 200 * 1024**3, "used": int(126 * 1024**3), "free": 65 * 1024**3, "pct": 66.0},
            {"mount": "/mnt/media", "device": "/dev/sdb1", "fstype": "ext4",
             "total": 4 * 1024**4, "used": int(3.25 * 1024**4), "free": int(0.75 * 1024**4), "pct": 81.2},
            {"mount": "/boot", "device": "/dev/sda2", "fstype": "ext4",
             "total": 2 * 1024**3, "used": int(0.4 * 1024**3), "free": int(1.5 * 1024**3), "pct": 21.0},
        ],
        "docker": {"error": None, "containers": [
            {"name": "plex", "state": "running", "health": "healthy", "status_text": "Up 12 days (healthy)", "short": "Up 12d", "bad": False, "warn": False},
            {"name": "sonarr", "state": "running", "health": "healthy", "status_text": "Up 9 days (healthy)", "short": "Up 9d", "bad": False, "warn": False},
            {"name": "radarr", "state": "running", "health": "healthy", "status_text": "Up 9 days (healthy)", "short": "Up 9d", "bad": False, "warn": False},
            {"name": "prowlarr", "state": "running", "health": None, "status_text": "Up 5 days", "short": "Up 5d", "bad": False, "warn": False},
            {"name": "overseerr", "state": "running", "health": None, "status_text": "Up 3 days", "short": "Up 3d", "bad": False, "warn": False},
            {"name": "transmission", "state": "running", "health": None, "status_text": "Up 2 days", "short": "Up 2d", "bad": False, "warn": False},
            {"name": "bazarr", "state": "running", "health": "unhealthy", "status_text": "Up 2 days (unhealthy)", "short": "Up 2d", "bad": True, "warn": False},
            {"name": "authentik-worker", "state": "exited", "health": None, "status_text": "Exited (137) 4 hours ago", "short": "exit 137", "bad": True, "warn": False},
            {"name": "duplicati", "state": "running", "health": None, "status_text": "Up 47 hours", "short": "Up 47h", "bad": False, "warn": False},
            {"name": "mosquitto", "state": "running", "health": None, "status_text": "Up 12 days", "short": "Up 12d", "bad": False, "warn": False},
        ]},
        "kuma": {
            "ok": True, "error": None,
            "up": 14, "down": 2, "pending": 0, "maintenance": 0, "unknown": 0,
            "monitors": [
                {"id": "1", "name": "Overseerr", "state": "down", "uptime": 98.72},
                {"id": "2", "name": "Plex", "state": "down", "uptime": 99.10},
                {"id": "3", "name": "Radarr", "state": "up", "uptime": 100.0},
                {"id": "4", "name": "Sonarr", "state": "up", "uptime": 100.0},
                {"id": "5", "name": "Prowlarr", "state": "up", "uptime": 99.98},
                {"id": "6", "name": "Bazarr", "state": "up", "uptime": 99.95},
                {"id": "7", "name": "Transmission", "state": "up", "uptime": 100.0},
                {"id": "8", "name": "Domain example.com", "state": "up", "uptime": 99.99},
                {"id": "9", "name": "Internet", "state": "up", "uptime": 99.87},
                {"id": "10", "name": "Authentik", "state": "up", "uptime": 100.0},
                {"id": "11", "name": "Garage (S3)", "state": "up", "uptime": 100.0},
                {"id": "12", "name": "Immich", "state": "up", "uptime": 99.93},
                {"id": "13", "name": "Duplicati", "state": "up", "uptime": 99.90},
                {"id": "14", "name": "Home Assistant", "state": "up", "uptime": 100.0},
                {"id": "15", "name": "Node-RED", "state": "up", "uptime": 100.0},
                {"id": "16", "name": "Mosquitto", "state": "up", "uptime": 100.0},
            ],
        },
        "errors": [],
    }
    snap["health"] = evaluate_health(snap)
    return snap


if __name__ == "__main__":
    import pprint
    pprint.pprint(Collector().collect())
