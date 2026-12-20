"""Render the single 240x240 monitoring screen for the SmallTV Ultra clock."""

from __future__ import annotations

import datetime as _dt
import io
import math
import os
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

W = H = 240
# Draw everything on a 4x canvas and downsample once with area averaging.
# Fonts are antialiased by FreeType on their own, but Pillow draws arcs, rings,
# rounded corners and scaled icons aliased at 1x; supersampling also gives
# fractional-pixel placement for text and icons. Keep the 4x canvas.
S = 4
FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")

BG = (9, 13, 19)
PANEL = (16, 24, 35)
PANEL_BORDER = (30, 44, 62)
TEXT = (230, 238, 247)
MUTED = (150, 169, 190)
DIM = (138, 156, 176)
GREEN = (52, 211, 153)
AMBER = (251, 191, 36)
RED = (248, 113, 113)
BLUE = (56, 189, 248)
TRACK = (24, 36, 52)

LEVEL_COLOR = {"ok": GREEN, "warn": AMBER, "problem": RED}
LEVEL_FILL = {"ok": (11, 38, 30), "warn": (44, 34, 12), "problem": (48, 17, 18)}


@lru_cache(maxsize=64)
def font(name: str, size: float) -> ImageFont.FreeTypeFont:
    files = {
        "regular": "Inter-Regular.ttf",
        "medium": "Inter-Medium.ttf",
        "semibold": "Inter-SemiBold.ttf",
        "bold": "Inter-Bold.ttf",
    }
    return ImageFont.truetype(os.path.join(FONT_DIR, files[name]), round(size * S))


@lru_cache(maxsize=128)
def _icon_mask(name: str, px: int) -> Image.Image:
    """Alpha mask for a Heroicons micro (20x20 solid) icon."""
    with Image.open(os.path.join(ICON_DIR, f"{name}.png")) as src:
        alpha = src.convert("RGBA").getchannel("A")
    return alpha.resize((px, px), Image.Resampling.LANCZOS)


class Canvas:
    """Draws in 240x240 logical coordinates onto an antialiased 4x canvas."""

    def __init__(self) -> None:
        self.img = Image.new("RGB", (W * S, H * S), BG)
        self.d = ImageDraw.Draw(self.img)

    def textlength(self, text: str, name: str, size: float) -> float:
        return self.d.textlength(text, font=font(name, size)) / S

    def fit(self, text: str, name: str, size: float, max_w: float) -> str:
        if self.textlength(text, name, size) <= max_w:
            return text
        ell = "…"
        while text and self.textlength(text + ell, name, size) > max_w:
            text = text[:-1]
        return (text.rstrip() + ell) if text else ell

    def text(self, x: float, y: float, text: str, name: str, size: float, fill: tuple,
             anchor: str = "la") -> None:
        self.d.text((x * S, y * S), text, font=font(name, size), fill=fill, anchor=anchor)

    def rrect(self, box: tuple, radius: float, fill: tuple | None = None,
              outline: tuple | None = None, width: float = 1) -> None:
        x0, y0, x1, y1 = box
        self.d.rounded_rectangle(
            (x0 * S, y0 * S, x1 * S, y1 * S),
            radius=radius * S,
            fill=fill,
            outline=outline,
            width=max(1, round(width * S)),
        )

    def ring(self, cx: float, cy: float, r: float, pct: float, color: tuple,
             width: float = 5) -> None:
        """Progress ring with a dark track, coloured arc and rounded end caps."""
        px = S
        w = max(1, round(width * px))
        box = ((cx - r) * px, (cy - r) * px, (cx + r) * px, (cy + r) * px)
        self.d.ellipse(box, outline=TRACK, width=w)
        pct = max(0.0, min(100.0, pct))
        if pct <= 0:
            return
        end = -90.0 + 360.0 * pct / 100.0
        self.d.arc(box, start=-90, end=end, fill=color, width=w)
        # Pillow arcs have flat ends; add round caps on the stroke centreline.
        radius = r * px - w / 2.0
        for angle in (-90.0, end):
            a = math.radians(angle)
            ex = cx * px + radius * math.cos(a)
            ey = cy * px + radius * math.sin(a)
            self.d.ellipse((ex - w / 2.0, ey - w / 2.0, ex + w / 2.0, ey + w / 2.0), fill=color)

    def icon(self, name: str, cx: float, cy: float, size: float, color: tuple) -> None:
        px = max(1, round(size * S))
        mask = _icon_mask(name, px)
        solid = Image.new("RGB", (px, px), color)
        left = round((cx - size / 2.0) * S)
        top = round((cy - size / 2.0) * S)
        self.img.paste(solid, (left, top), mask)

    def finish(self) -> Image.Image:
        return self.img.resize((W, H), Image.Resampling.BOX)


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


def normalize_time_format(value: str | None) -> str:
    """Return '12h' (default) or '24h'; TIME_FORMAT env var."""
    fmt = (value or "12h").strip().lower()
    if fmt in ("12h", "12"):
        return "12h"
    if fmt in ("24h", "24"):
        return "24h"
    raise ValueError(f"TIME_FORMAT must be '12h' or '24h', got {value!r}")


def fmt_time(now: _dt.datetime, time_format: str = "12h") -> str:
    if normalize_time_format(time_format) == "24h":
        return now.strftime("%H:%M")
    hour = now.hour % 12 or 12
    ampm = "AM" if now.hour < 12 else "PM"
    return f"{hour}:{now.minute:02d} {ampm}"


def _icon_text(c: Canvas, cx: float, cy: float, icon: str, label: str, name: str,
               size: float, fill: tuple, icon_size: float | None = None,
               icon_color: tuple | None = None, gap: float = 5) -> None:
    """Draw an icon + text group centred horizontally at cx, vertically at cy."""
    icon_size = icon_size or round(size * 1.05)
    text_w = c.textlength(label, name, size)
    total = icon_size + gap + text_w
    left = cx - total / 2.0
    c.icon(icon, left + icon_size / 2.0, cy, icon_size, icon_color or fill)
    c.text(left + icon_size + gap, cy, label, name, size, fill, anchor="lm")


def _card(c: Canvas, x: float, y: float, icon: str, value: str, color: tuple,
          pct: float) -> None:
    """Compact gauge card: thin ring with a larger icon, big number underneath."""
    cw, ch = 54, 60
    cx = x + cw / 2.0
    c.rrect((x, y, x + cw, y + ch), radius=7, fill=PANEL, outline=PANEL_BORDER)
    c.ring(cx, y + 21.5, 17, pct, color, width=3)
    c.icon(icon, cx, y + 21.5, 18, MUTED)
    c.text(cx, y + 49.5, value, "bold", 14, color, anchor="mm")


def _down_items(snap: dict) -> list[tuple[str, str, str]]:
    """Only unhealthy services as (name, reason, source) triples."""
    items: list[tuple[str, str, str]] = []
    kuma = snap["kuma"]
    if not kuma["ok"]:
        items.append(("Uptime Kuma", "offline", "kuma"))
    else:
        for m in kuma.get("monitors") or []:
            if m["state"] == "down":
                items.append((m["name"], "down", "kuma"))
    docker = snap["docker"]
    if docker["error"]:
        items.append(("Docker", "offline", "docker"))
    else:
        for c in docker["containers"]:
            if c.get("ignored") or not c.get("bad"):
                continue
            if c.get("health") == "unhealthy":
                reason = "unhealthy"
            elif c["state"] != "running":
                reason = c.get("short") or c["state"]
            else:
                reason = "down"
            items.append((c["name"], reason, "docker"))
    return items


def _down_services(snap: dict) -> list[tuple[str, str]]:
    """Backwards-compatible (name, reason) view of the unhealthy services."""
    return [(name, reason) for name, reason, _ in _down_items(snap)]


def _services_panel(c: Canvas, snap: dict, items: list[tuple[str, str, str]]) -> None:
    top, bottom = 118, 235
    outline = (86, 34, 38) if items else PANEL_BORDER
    c.rrect((5, top, W - 5, bottom), radius=8, fill=PANEL, outline=outline)
    hy = top + 12

    if not items:
        c.icon("squares-2x2", 18, hy, 20, MUTED)
        c.text(32, top + 5, "SERVICES", "semibold", 11, MUTED)

        _icon_text(c, W / 2.0, top + 50, "circle-check", "ALL SERVICES UP", "semibold", 12,
                   GREEN, icon_size=20, gap=7)

        kuma = snap["kuma"]
        docker = snap["docker"]
        n_kuma = len(kuma.get("monitors") or []) if kuma["ok"] else 0
        containers = docker.get("containers") or [] if not docker["error"] else []
        running = sum(1 for x in containers if x["state"] == "running")
        _summary_counts(c, W / 2.0, top + 80,
                        [("heart-pulse", str(n_kuma)), ("container", str(running))])
        return

    c.icon("squares-2x2", 18, hy, 20, RED)
    c.text(32, top + 5, "SERVICES DOWN", "semibold", 11, RED)
    c.text(W - 11, top + 5, str(len(items)), "semibold", 11, RED, anchor="ra")

    rows = items[:6] if len(items) <= 6 else items[:5]
    shown: list[tuple[str, str, str]] = list(rows)
    if len(items) > 6:
        shown.append((f"+{len(items) - 5} more", "", ""))
    y = top + 22.5
    for i, (name, reason, source) in enumerate(shown):
        if i == 5 and name.startswith("+"):
            c.text(26, y, name, "medium", 12, MUTED)
            break
        icon = "container" if source == "docker" else "heart-pulse"
        c.icon(icon, 16, y + 8, 16, RED)
        reason_w = c.textlength(reason, "regular", 12) if reason else 0
        max_name = (W - 11) - reason_w - 7 - 26 if reason else W - 11 - 26
        c.text(26, y, c.fit(name, "medium", 12, max_name), "medium", 12, TEXT)
        if reason:
            c.text(W - 11, y + 0.5, reason, "regular", 12, RED, anchor="ra")
        y += 15.5


def _summary_counts(c: Canvas, cx: float, cy: float, groups: list[tuple[str, str]]) -> None:
    """Centred icon+count pairs, e.g. [heart-pulse 14] [container 8]."""
    icon_size, gap, sep = 16, 4, 12
    widths = [icon_size + gap + c.textlength(count, "medium", 12) for _, count in groups]
    total = sum(widths) + sep * (len(groups) - 1)
    x = cx - total / 2.0
    for idx, ((icon, count), width) in enumerate(zip(groups, widths)):
        c.icon(icon, x + icon_size / 2.0, cy, icon_size, MUTED)
        c.text(x + icon_size + gap, cy, count, "medium", 12, MUTED, anchor="lm")
        x += width
        if idx < len(groups) - 1:
            c.text(x + sep / 2.0, cy, "·", "medium", 12, MUTED, anchor="mm")
            x += sep


def page_screen(snap: dict, now: _dt.datetime | None = None,
                time_format: str = "12h") -> Image.Image:
    """The one monitoring screen: header, banner, four rings, down services."""
    now = now or _dt.datetime.now()
    time_format = normalize_time_format(time_format)
    c = Canvas()
    health = snap["health"]
    level = health["level"]
    color = LEVEL_COLOR[level]
    items = _down_items(snap)

    # Header: uptime on the left, current time on the right (no hostname)
    c.icon("clock", 14, 12, 20, MUTED)
    c.text(28, 12, fmt_uptime(snap["uptime"]), "medium", 13, TEXT, anchor="lm")
    c.text(W - 8, 12, fmt_time(now, time_format), "bold", 14, TEXT, anchor="rm")

    # Status banner directly under the header
    c.rrect((5, 24, W - 5, 50), radius=8, fill=LEVEL_FILL[level], outline=color)
    if level == "problem":
        label = f"{len(items)} SERVICE{'S' if len(items) != 1 else ''} DOWN" if items else "PROBLEM"
        banner_icon = "triangle-alert"
    elif level == "warn":
        label, banner_icon = "WARNING", "triangle-alert"
    else:
        label, banner_icon = "ALL OK", "circle-check"
    _icon_text(c, W / 2.0, 37, banner_icon, label, "bold", 13, color,
               icon_size=20, gap=6)

    # Compact rings across one row: CPU, memory, worst disk, temperature (or swap)
    dcpu = snap.get("cpu_pct")
    cpu = dcpu if dcpu is not None else 0.0
    cpu_col = GREEN if cpu < 75 else AMBER if cpu < 90 else RED
    mem = snap["mem"]
    disks = snap.get("disks") or []
    if disks:
        worst = max(disks, key=lambda x: x["pct"])
        disk_val, disk_pct, disk_col = f"{worst['pct']:.0f}%", worst["pct"], _sev_color(worst["pct"])
    else:
        disk_val, disk_pct, disk_col = "n/a", 0.0, DIM

    temp = snap.get("temp")
    if temp is not None:
        t_col = GREEN if temp < 75 else AMBER if temp < 85 else RED
        temp_val, temp_pct, temp_icon = f"{temp:.0f}°C", temp, "thermometer"
    elif mem.get("swap_total", 0) > 0:
        t_col = _sev_color(mem["swap_pct"], 50, 80)
        temp_val, temp_pct, temp_icon = f"{mem['swap_pct']:.0f}%", mem["swap_pct"], "arrow-left-right"
    else:
        t_col, temp_val, temp_pct, temp_icon = DIM, "n/a", 0.0, "thermometer"

    # Memory only warns above 95% (amber) / 98% (red).
    mem_col = _sev_color(mem["pct"], warn=95, crit=98)
    cards = [
        (6, 54, "cpu", f"{cpu:.0f}%" if dcpu is not None else "--", cpu_col, cpu),
        (64, 54, "memory-stick", f"{mem['pct']:.0f}%", mem_col, mem["pct"]),
        (122, 54, "hard-drive", disk_val, disk_col, disk_pct),
        (180, 54, temp_icon, temp_val, t_col, temp_pct),
    ]
    for card in cards:
        _card(c, *card)

    _services_panel(c, snap, items)
    return c.finish()


def render_pages(snap: dict, now: _dt.datetime | None = None,
                 time_format: str = "12h") -> list[tuple[str, Image.Image]]:
    """Return the single screen as a one-element list for the app loop."""
    return [("screen", page_screen(snap, now, time_format))]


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
