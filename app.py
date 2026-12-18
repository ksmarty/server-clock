#!/usr/bin/env python3
"""Server monitoring dashboard for a SmallTV Ultra clock (240x240)."""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
import signal
import sys
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from collector import Collector, mock_snapshot
from device import ClockError, UltraClock
from render import encode_jpeg, normalize_time_format, render_pages

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("server-clock")


def env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def resolve_timezone(name: str | None) -> ZoneInfo | None:
    """Resolve an IANA timezone name (the TZ env var); empty means system local time."""
    if name is None:
        return None
    name = name.strip().lstrip(":")
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"unknown timezone in TZ: {name!r}") from exc


def current_time(tz: ZoneInfo | None) -> dt.datetime:
    return dt.datetime.now(tz) if tz is not None else dt.datetime.now()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--preview", metavar="DIR", help="render the screen with sample data into DIR and exit")
    ap.add_argument("--preview-live", metavar="DIR", help="render the screen with live data into DIR and exit")
    args = ap.parse_args()

    try:
        timezone = resolve_timezone(os.environ.get("TZ"))
        time_format = normalize_time_format(os.environ.get("TIME_FORMAT"))
    except ValueError as exc:
        log.error("%s", exc)
        return 2

    if args.preview:
        _preview(args.preview, mock_snapshot(), timezone, time_format)
        return 0
    if args.preview_live:
        col = Collector(
            host_root=os.environ.get("HOST_ROOT", "/host"),
            docker_sock=os.environ.get("DOCKER_SOCK", "/var/run/docker.sock"),
            kuma_url=os.environ.get("KUMA_URL", "http://localhost:3001"),
            kuma_page=os.environ.get("KUMA_PAGE", "main"),
        )
        col.collect()
        time.sleep(1.5)
        snap = col.collect()
        _preview(args.preview_live, snap, timezone, time_format)
        return 0

    clock_url = os.environ.get("CLOCK_URL", "").strip().rstrip("/")
    if not clock_url:
        log.error("CLOCK_URL is not set (for example CLOCK_URL=http://clock.local)")
        return 2
    interval = float(os.environ.get("PAGE_INTERVAL", "5"))
    if interval <= 0:
        log.error("PAGE_INTERVAL must be greater than 0")
        return 2
    kuma_url = os.environ.get("KUMA_URL", "http://localhost:3001")
    kuma_page = os.environ.get("KUMA_PAGE", "main")
    host_root = os.environ.get("HOST_ROOT", "/host")
    docker_sock = os.environ.get("DOCKER_SOCK", "/var/run/docker.sock")
    restore_on_exit = env_bool("RESTORE_ON_EXIT", True)

    collector = Collector(host_root, docker_sock, kuma_url, kuma_page)
    clock_timeout = float(os.environ.get("CLOCK_TIMEOUT", "10"))
    clock = UltraClock(clock_url, timeout=clock_timeout)
    original: dict | None = None

    def shutdown(signum, _frame):
        log.info("received signal %s, stopping", signum)
        if original is not None and restore_on_exit:
            log.info("restoring clock settings (theme/album)")
            clock.restore(original)
        sys.exit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    # warm-up sample so CPU/network deltas are valid on the first real page
    try:
        info = clock.info()
        log.info("clock: %s %s", info.get("m"), info.get("v"))
    except ClockError as exc:
        log.warning("clock not answering /v.json yet: %s", exc)
    try:
        original = clock.capture()
        clock.prepare(original)
        log.info("clock prepared (original settings: theme=%s autoplay=%s)", original.get("theme"), original.get("autoplay"))
    except ClockError as exc:
        log.warning("could not prepare clock yet: %s", exc)

    try:
        collector.collect()
    except Exception as exc:  # noqa: BLE001
        log.warning("warm-up collect failed: %s", exc)
    time.sleep(min(2.0, interval))

    while True:
        started = time.monotonic()
        try:
            snap = collector.collect()
        except Exception as exc:  # noqa: BLE001
            log.exception("collection failed: %s", exc)
            time.sleep(interval)
            continue
        now = current_time(timezone)
        name, img = render_pages(snap, now, time_format)[0]
        try:
            data = encode_jpeg(img)
            if original is None:
                # clock was unreachable at startup; try again now
                original = clock.capture()
                clock.prepare(original)
            clock.push(data)
            log.info("screen %s -> clock (%d bytes, health=%s)", name, len(data), snap["health"]["level"])
        except ClockError as exc:
            log.warning("push %s failed: %s", name, exc)
        except Exception:  # noqa: BLE001
            log.exception("unexpected error while pushing %s", name)
        elapsed = time.monotonic() - started
        time.sleep(max(0.2, interval - elapsed))


def _preview(directory: str, snap: dict, timezone: ZoneInfo | None = None,
             time_format: str = "12h") -> None:
    from PIL import Image

    os.makedirs(directory, exist_ok=True)
    pages = render_pages(snap, current_time(timezone), time_format)
    thumbs = []
    for i, (name, img) in enumerate(pages):
        data = encode_jpeg(img)
        path = os.path.join(directory, f"{i:02d}-{name.replace(':', '-')}.jpg")
        with open(path, "wb") as fh:
            fh.write(data)
        print(f"{path} ({len(data)} bytes)")
        thumbs.append(img.resize((240, 240), Image.Resampling.NEAREST))
    # contact sheet
    cols = min(4, len(thumbs))
    rows = (len(thumbs) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * 244 + 4, rows * 244 + 4), (40, 40, 40))
    for i, th in enumerate(thumbs):
        sheet.paste(th, (4 + (i % cols) * 244, 4 + (i // cols) * 244))
    sheet.save(os.path.join(directory, "contact.png"))


if __name__ == "__main__":
    raise SystemExit(main())
