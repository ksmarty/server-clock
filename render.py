"""Render the single 240x240 monitoring screen for the SmallTV Ultra clock."""

from __future__ import annotations

import datetime as _dt
import io
import os
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

W = H = 240
FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")

BG = (9, 13, 19)
PANEL = (16, 24, 35)
PANEL_BORDER = (30, 44, 62)
TEXT = (230, 238, 247)
MUTED = (138, 158, 180)
DIM = (118, 138, 162)
GREEN = (52, 211, 153)
AMBER = (251, 191, 36)
RED = (248, 113, 113)
BLUE = (56, 189, 248)
TRACK = (24, 36, 52)

LEVEL_COLOR = {"ok": GREEN, "warn": AMBER, "problem": RED}
LEVEL_FILL = {"ok": (11, 38, 30), "warn": (44, 34, 12), "problem": (48, 17, 18)}


@lru_cache(maxsize=64)
def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    files = {"orbitron": "orbitron.ttf", "manrope": "manrope.ttf", "pixel": "press-start-2p.ttf"}
    return ImageFont.truetype(os.path.join(FONT_DIR, files[name]), size)


def _fit(draw: ImageDraw.ImageDraw, text: str, fnt: ImageFont.FreeTypeFont, max_w: float) -> str:
    if draw.textlength(text, font=fnt) <= max_w:
        return text
    ell = "…"
    while text and draw.textlength(text + ell, font=fnt) > max_w:
        text = text[:-1]
    return (text.rstrip() + ell) if text else ell


def _sev_color(pct: float, warn: float = 80, crit: float = 90) -> tuple:
    if pct >= crit:
        return RED
    if pct >= warn:
        return AMBER
    return GREEN


def fmt_bytes(n: float) -> str:
    n = float(n)
    for unit in ("B", "K", "M", "G", "T"):
        if abs(n) < 1024 or unit == "T":
            if unit in ("B", "K") or n >= 100:
                return f"{n:.0f}{unit}"
            return f"{n:.1f}{unit}"
        n /= 1024.0
    return f"{n:.1f}T"


def fmt_uptime(sec: float) -> str:
    sec = int(max(0, sec))
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m}m"
    return f"{m}m"


def _ring(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int, pct: float, color: tuple, width: int = 5) -> None:
    """Draw a simple progress ring: dark track plus a coloured arc."""
    box = (cx - r, cy - r, cx + r, cy + r)
    draw.ellipse(box, outline=TRACK, width=width)
    pct = max(0.0, min(100.0, pct))
    if pct <= 0:
        return
    draw.arc(box, start=-90, end=-90 + 360.0 * pct / 100.0, fill=color, width=width)


def _card(d: ImageDraw.ImageDraw, x: int, y: int, label: str, value: str, color: tuple,
          pct: float, sub: str) -> None:
    """A ring on the left with label, big value and small detail on the right."""
    cw, ch = 112, 46
    d.rounded_rectangle((x, y, x + cw, y + ch), radius=7, fill=PANEL, outline=PANEL_BORDER)
    _ring(d, x + 24, y + ch // 2, 18, pct, color)
    d.text((x + 50, y + 3), label, font=font("manrope", 9), fill=MUTED)
    d.text((x + 50, y + 14), value, font=font("orbitron", 14), fill=color)
    d.text((x + 50, y + 32), _fit(d, sub, font("manrope", 9), 58), font=font("manrope", 9), fill=DIM)


def _down_services(snap: dict) -> list[tuple[str, str]]:
    """Only unhealthy services: down Kuma monitors and bad Docker containers."""
    items: list[tuple[str, str]] = []
    kuma = snap["kuma"]
    if not kuma["ok"]:
        items.append(("Uptime Kuma", "offline"))
    else:
        for m in kuma.get("monitors") or []:
            if m["state"] == "down":
                items.append((m["name"], "down"))
    docker = snap["docker"]
    if docker["error"]:
        items.append(("Docker", "offline"))
    else:
        for c in docker["containers"]:
            if not c.get("bad"):
                continue
            if c.get("health") == "unhealthy":
                reason = "unhealthy"
            elif c["state"] != "running":
                reason = c.get("short") or c["state"]
            else:
                reason = "down"
            items.append((c["name"], reason))
    return items


def _services_panel(d: ImageDraw.ImageDraw, snap: dict, items: list[tuple[str, str]]) -> None:
    top, bottom = 161, 235
    outline = (86, 34, 38) if items else PANEL_BORDER
    d.rounded_rectangle((5, top, W - 5, bottom), radius=7, fill=PANEL, outline=outline)

    if not items:
        d.text((11, top + 5), "SERVICES", font=font("orbitron", 9), fill=MUTED)
        d.text((W - 11, top + 5), "ALL UP", font=font("orbitron", 9), fill=GREEN, anchor="ra")
        kuma = snap["kuma"]
        docker = snap["docker"]
        n_kuma = len(kuma.get("monitors") or []) if kuma["ok"] else 0
        containers = docker.get("containers") or [] if not docker["error"] else []
        running = sum(1 for c in containers if c["state"] == "running")
        d.text((W / 2, top + 27), "ALL SERVICES UP", font=font("orbitron", 12), fill=GREEN, anchor="ma")
        summary = f"{n_kuma} Kuma · {running} containers"
        d.text((W / 2, top + 47), summary, font=font("manrope", 9), fill=MUTED, anchor="ma")
        return

    d.text((11, top + 5), "SERVICES DOWN", font=font("orbitron", 9), fill=RED)
    d.text((W - 11, top + 5), str(len(items)), font=font("orbitron", 9), fill=RED, anchor="ra")
    rows = items[:4] if len(items) <= 4 else items[:3]
    shown = list(rows)
    if len(items) > 4:
        shown.append((f"+{len(items) - 3} more", ""))
    y = top + 17
    for i, (name, reason) in enumerate(shown):
        if i == 3 and shown[i][0].startswith("+"):
            d.text((20, y), name, font=font("manrope", 9), fill=MUTED)
            break
        d.ellipse((10, y + 4, 16, y + 10), fill=RED)
        d.text((20, y), _fit(d, name, font("manrope", 10), 132), font=font("manrope", 10), fill=TEXT)
        if reason:
            d.text((W - 11, y + 1), reason, font=font("manrope", 8), fill=RED, anchor="ra")
        y += 14


def page_screen(snap: dict, now: _dt.datetime | None = None) -> Image.Image:
    """The one monitoring screen: status, four rings, and down services only."""
    now = now or _dt.datetime.now()
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    health = snap["health"]
    level = health["level"]
    color = LEVEL_COLOR[level]
    items = _down_services(snap)

    # Header: hostname, uptime, clock time
    d.text((8, 5), _fit(d, snap["hostname"], font("manrope", 12), 150), font=font("manrope", 12), fill=TEXT)
    d.text((8, 19), "up " + fmt_uptime(snap["uptime"]), font=font("manrope", 8), fill=MUTED)
    d.text((W - 8, 4), now.strftime("%H:%M"), font=font("orbitron", 13), fill=TEXT, anchor="ra")

    # Status banner
    d.rounded_rectangle((5, 31, W - 5, 54), radius=7, fill=LEVEL_FILL[level], outline=color)
    if level == "problem":
        label = f"{len(items)} SERVICE{'S' if len(items) != 1 else ''} DOWN" if items else "PROBLEM"
    elif level == "warn":
        label = "WARNING"
    else:
        label = "ALL OK"
    d.text((W / 2, 42), label, font=font("orbitron", 12), fill=color, anchor="mm")

    # Rings: CPU, memory, worst disk, temperature (or swap when no sensor)
    dcpu = snap.get("cpu_pct")
    cpu = dcpu if dcpu is not None else 0.0
    cpu_col = GREEN if cpu < 75 else AMBER if cpu < 90 else RED
    mem = snap["mem"]
    disks = snap.get("disks") or []
    if disks:
        worst = max(disks, key=lambda x: x["pct"])
        disk_val, disk_pct, disk_col = f"{worst['pct']:.0f}%", worst["pct"], _sev_color(worst["pct"])
        disk_sub = worst["mount"]
    else:
        disk_val, disk_pct, disk_col, disk_sub = "n/a", 0.0, DIM, "no disks"

    temp = snap.get("temp")
    if temp is not None:
        t_col = GREEN if temp < 75 else AMBER if temp < 85 else RED
        temp_val, temp_pct, temp_label, temp_sub = f"{temp:.0f}°C", temp, "TEMP", "sensor"
    elif mem.get("swap_total", 0) > 0:
        t_col = _sev_color(mem["swap_pct"], 50, 80)
        temp_val, temp_pct, temp_label = f"{mem['swap_pct']:.0f}%", mem["swap_pct"], "SWAP"
        temp_sub = f"{fmt_bytes(mem['swap_used'])} / {fmt_bytes(mem['swap_total'])}"
    else:
        t_col, temp_val, temp_pct, temp_label, temp_sub = DIM, "n/a", 0.0, "TEMP", "no sensor"

    cards = [
        (5, 60, "CPU", f"{cpu:.0f}%" if dcpu is not None else "--", cpu_col, cpu,
         f"load {snap['load'][0]:.2f}"),
        (123, 60, "MEMORY", f"{mem['pct']:.0f}%", _sev_color(mem["pct"]), mem["pct"],
         f"{fmt_bytes(mem['used'])} / {fmt_bytes(mem['total'])}"),
        (5, 110, "DISK", disk_val, disk_col, disk_pct, disk_sub),
        (123, 110, temp_label, temp_val, t_col, temp_pct, temp_sub),
    ]
    for card in cards:
        _card(d, *card)

    _services_panel(d, snap, items)
    return img


def render_pages(snap: dict, now: _dt.datetime | None = None) -> list[tuple[str, Image.Image]]:
    """Return the single screen as a one-element list for the app loop."""
    return [("screen", page_screen(snap, now))]


def encode_jpeg(img: Image.Image, max_bytes: int = 60000) -> bytes:
    """Encode as a baseline JPEG without chroma subsampling.

    The clock shows sharp, coloured text on a dark background, where 4:2:0
    subsampling produces visible colour fringing and block artifacts. 4:4:4
    keeps edges crisp; quality is reduced only if the 60 KB limit requires it.
    """
    rgb = img.convert("RGB")
    for quality in (100, 97, 95, 92, 90, 85, 80, 70, 60, 50):
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=quality, optimize=True, subsampling=0)
        data = buf.getvalue()
        if len(data) <= max_bytes:
            return data
    return data
