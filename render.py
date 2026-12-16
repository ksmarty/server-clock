"""Render 240x240 monitoring pages for the SmallTV Ultra clock."""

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
DIM = (92, 110, 132)
GREEN = (52, 211, 153)
AMBER = (251, 191, 36)
RED = (248, 113, 113)
BLUE = (56, 189, 248)
TRACK = (24, 36, 52)

LEVEL_COLOR = {"ok": GREEN, "warn": AMBER, "problem": RED}
STATE_COLOR = {
    "up": GREEN, "down": RED, "pending": AMBER, "maintenance": BLUE, "unknown": DIM,
}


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


def fmt_rate(n: float) -> str:
    return fmt_bytes(n) + "/s"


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


def _bar(draw: ImageDraw.ImageDraw, x: int, y: int, w: int, h: int, pct: float, color: tuple) -> None:
    pct = max(0.0, min(100.0, pct))
    draw.rounded_rectangle((x, y, x + w, y + h), radius=h / 2, fill=TRACK)
    if pct > 0:
        fw = max(h, int(round(w * pct / 100.0)))
        draw.rounded_rectangle((x, y, x + fw, y + h), radius=h / 2, fill=color)


def _frame(draw: ImageDraw.ImageDraw, title: str, now: _dt.datetime, page_idx: int, page_count: int) -> None:
    draw.rectangle((0, 0, W, 24), fill=BG)
    draw.text((7, 6), title.upper(), font=font("orbitron", 11), fill=TEXT)
    draw.text((W - 7, 6), now.strftime("%H:%M"), font=font("orbitron", 11), fill=MUTED, anchor="ra")
    draw.line((0, 26, W, 26), fill=PANEL_BORDER)
    # footer page dots
    dots_w = page_count * 7 - 3
    x0 = (W - dots_w) / 2
    for i in range(page_count):
        cx = x0 + i * 7 + 1.5
        color = BLUE if i == page_idx else (44, 60, 82)
        draw.ellipse((cx - 1.5, 233 - 1.5, cx + 1.5, 233 + 1.5), fill=color)


# ---------------------------------------------------------------------------
# Page builders. Each receives (snap, now) and returns a list of PIL images
# (more than one when the list needs pagination).
# ---------------------------------------------------------------------------

def page_overview(snap: dict) -> Image.Image:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    health = snap["health"]
    level = health["level"]
    color = LEVEL_COLOR[level]

    # status banner
    banner_fill = {"ok": (11, 38, 30), "warn": (44, 34, 12), "problem": (48, 17, 18)}[level]
    d.rounded_rectangle((5, 31, W - 5, 73), radius=8, fill=banner_fill, outline=color, width=1)
    label = {"ok": "ALL OK", "warn": "WARNING", "problem": "PROBLEM"}[level]
    d.text((W / 2, 38), label, font=font("orbitron", 17), fill=color, anchor="ma")
    if health["issues"] or health["warnings"]:
        detail = (health["issues"] or health["warnings"])[0]
        if len(health["issues"]) + len(health["warnings"]) > 1:
            detail += f" (+{len(health['issues']) + len(health['warnings']) - 1})"
    else:
        detail = "all checks passing"
    d.text((W / 2, 59), _fit(d, detail, font("manrope", 9), W - 24), font=font("manrope", 9), fill=MUTED, anchor="ma")

    # host + uptime
    d.text((7, 79), _fit(d, snap["hostname"], font("manrope", 10), 130), font=font("manrope", 10), fill=TEXT)
    d.text((W - 7, 79), "up " + fmt_uptime(snap["uptime"]), font=font("manrope", 9), fill=MUTED, anchor="ra")

    kuma = snap["kuma"]
    docker = snap["docker"]
    disks = snap["disks"]
    mem = snap["mem"]
    worst_disk = max((x["pct"] for x in disks), default=0.0)
    worst_mount = max(disks, key=lambda x: x["pct"])["mount"] if disks else "-"
    containers = docker["containers"]
    running = sum(1 for c in containers if c["state"] == "running")
    bad_containers = sum(1 for c in containers if c["bad"] or c["warn"])

    if not kuma["ok"]:
        kuma_val, kuma_sub, kuma_col = "ERR", "offline", RED
    elif kuma["down"]:
        kuma_val, kuma_sub, kuma_col = f"{kuma['up']}/{kuma['up'] + kuma['down'] + kuma['pending'] + kuma['maintenance'] + kuma['unknown']}", f"{kuma['down']} down", RED
    else:
        total_m = kuma["up"] + kuma["pending"] + kuma["maintenance"] + kuma["unknown"]
        kuma_val, kuma_sub, kuma_col = f"{kuma['up']}/{total_m}", "all up", GREEN

    if docker["error"]:
        dock_val, dock_sub, dock_col = "ERR", "offline", RED
    elif bad_containers:
        dock_val, dock_sub, dock_col = f"{running}/{len(containers)}", f"{bad_containers} issue" + ("s" if bad_containers > 1 else ""), RED
    else:
        dock_val, dock_sub, dock_col = f"{running}/{len(containers)}", "running", GREEN

    cpu_pct = snap["cpu_pct"]
    tiles = [
        ("KUMA", kuma_val, kuma_sub, kuma_col),
        ("DOCKER", dock_val, dock_sub, dock_col),
        ("DISK", f"{worst_disk:.0f}%" if disks else "n/a", os.path.basename(worst_mount) or "/", _sev_color(worst_disk) if disks else DIM),
        ("CPU", f"{cpu_pct:.0f}%" if cpu_pct is not None else "n/a", f"load {snap['load'][0]:.2f}", GREEN if (cpu_pct or 0) < 80 else AMBER),
        ("MEM", f"{mem['pct']:.0f}%", f"{fmt_bytes(mem['used'])}/{fmt_bytes(mem['total'])}", _sev_color(mem["pct"], 80, 90)),
        ("TEMP", f"{snap['temp']:.0f}°C" if snap.get("temp") is not None else "n/a", "sensor", GREEN if (snap.get("temp") or 0) < 75 else AMBER),
    ]
    if snap.get("temp") is None:
        tiles[-1] = ("UPTIME", fmt_uptime(snap["uptime"]), "since boot", BLUE)

    tx, ty, tw, th, gap = 5, 96, 113, 40, 4
    for i, (lab, val, sub, col) in enumerate(tiles):
        x = tx + (i % 2) * (tw + gap)
        y = ty + (i // 2) * (th + gap)
        d.rounded_rectangle((x, y, x + tw, y + th), radius=7, fill=PANEL, outline=PANEL_BORDER)
        d.text((x + 6, y + 4), lab, font=font("manrope", 8), fill=MUTED)
        d.text((x + 6, y + 14), val, font=font("orbitron", 15), fill=col)
        d.text((x + tw - 6, y + th - 5), _fit(d, sub, font("manrope", 8), tw - 12), font=font("manrope", 8), fill=DIM, anchor="rs")
    return img


def page_kuma(snap: dict) -> list[Image.Image]:
    kuma = snap["kuma"]
    rows_per_page = 8
    monitors = kuma.get("monitors") or []
    pages = max(1, (len(monitors) + rows_per_page - 1) // rows_per_page)
    out = []
    for p in range(pages):
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        # subheader
        if not kuma["ok"]:
            d.rounded_rectangle((5, 48, W - 5, 110), radius=8, fill=(40, 18, 20), outline=RED)
            d.text((W / 2, 60), "UNAVAILABLE", font=font("orbitron", 11), fill=RED, anchor="ma")
            d.text((W / 2, 82), _fit(d, kuma.get("error") or "cannot reach server", font("manrope", 8), W - 24),
                   font=font("manrope", 8), fill=MUTED, anchor="ma")
            out.append(img)
            continue
        d.text((7, 32), f"{kuma['up']} UP", font=font("orbitron", 8), fill=GREEN)
        xoff = 7 + d.textlength(f"{kuma['up']} UP", font=font("orbitron", 8)) + 8
        if kuma["down"]:
            d.text((xoff, 32), f"{kuma['down']} DOWN", font=font("orbitron", 8), fill=RED)
        elif kuma["pending"]:
            d.text((xoff, 32), f"{kuma['pending']} PENDING", font=font("orbitron", 8), fill=AMBER)
        d.text((W - 7, 32), "24h uptime", font=font("manrope", 8), fill=DIM, anchor="ra")
        d.line((5, 44, W - 5, 44), fill=PANEL_BORDER)
        if not monitors:
            d.text((W / 2, 88), "No monitors yet", font=font("orbitron", 10), fill=AMBER, anchor="ma")
            for i, line in enumerate(("Add monitors to the", "'main' status page", "in Uptime Kuma")):
                d.text((W / 2, 112 + i * 16), line, font=font("manrope", 9), fill=MUTED, anchor="ma")
            out.append(img)
            continue
        chunk = monitors[p * rows_per_page:(p + 1) * rows_per_page]
        y = 47
        for m in chunk:
            col = STATE_COLOR.get(m["state"], DIM)
            if m["state"] == "down":
                d.rounded_rectangle((4, y - 1, W - 4, y + 19), radius=5, fill=(40, 16, 18))
            d.ellipse((8, y + 7, 16, y + 15), fill=col)
            name = _fit(d, m["name"], font("manrope", 11), 142)
            d.text((21, y + 3), name, font=font("manrope", 11), fill=TEXT)
            if m["state"] == "down":
                right = "DOWN"
                rcol = RED
            elif m["uptime"] is not None:
                right = f"{m['uptime']:.2f}%"
                rcol = MUTED if m["state"] == "up" else col
            else:
                right = m["state"].upper() if m["state"] != "maintenance" else "MAINT"
                rcol = col
            d.text((W - 8, y + 4), right, font=font("manrope", 9), fill=rcol, anchor="ra")
            y += 22
        if pages > 1:
            d.text((W - 7, 213), f"{p + 1}/{pages}", font=font("manrope", 8), fill=DIM, anchor="ra")
        out.append(img)
    return out


def page_docker(snap: dict) -> list[Image.Image]:
    docker = snap["docker"]
    containers = docker.get("containers") or []
    rows_per_page = 8
    pages = max(1, (len(containers) + rows_per_page - 1) // rows_per_page)
    out = []
    for p in range(pages):
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        if docker["error"]:
            d.rounded_rectangle((5, 48, W - 5, 110), radius=8, fill=(40, 18, 20), outline=RED)
            d.text((W / 2, 60), "UNAVAILABLE", font=font("orbitron", 11), fill=RED, anchor="ma")
            d.text((W / 2, 82), _fit(d, docker["error"], font("manrope", 8), W - 24), font=font("manrope", 8), fill=MUTED, anchor="ma")
            out.append(img)
            continue
        running = sum(1 for c in containers if c["state"] == "running")
        bad = sum(1 for c in containers if c["bad"] or c["warn"])
        d.text((7, 32), f"{running}/{len(containers)} RUNNING", font=font("orbitron", 8), fill=GREEN if not bad else AMBER)
        if bad:
            d.text((W - 7, 32), f"{bad} ISSUE" + ("S" if bad > 1 else ""), font=font("orbitron", 8), fill=RED, anchor="ra")
        d.line((5, 44, W - 5, 44), fill=PANEL_BORDER)
        if not containers:
            d.text((W / 2, 100), "no containers", font=font("manrope", 10), fill=MUTED, anchor="ma")
            out.append(img)
            continue
        y = 47
        for c in containers[p * rows_per_page:(p + 1) * rows_per_page]:
            if c["bad"]:
                col = RED
            elif c["warn"]:
                col = AMBER
            elif c["state"] == "running":
                col = GREEN
            else:
                col = DIM
            if c["bad"]:
                d.rounded_rectangle((4, y - 1, W - 4, y + 19), radius=5, fill=(40, 16, 18))
            d.ellipse((8, y + 7, 16, y + 15), fill=col)
            d.text((21, y + 3), _fit(d, c["name"], font("manrope", 11), 142), font=font("manrope", 11), fill=TEXT)
            if c["health"] == "unhealthy":
                right = "unhealthy"
            elif c["state"] == "running":
                right = c["short"].removeprefix("Up ") if c["short"].startswith("Up ") else c["short"]
            else:
                right = c["short"]
            d.text((W - 8, y + 4), right, font=font("manrope", 9), fill=col if c["bad"] or c["warn"] else MUTED, anchor="ra")
            y += 22
        if pages > 1:
            d.text((W - 7, 213), f"{p + 1}/{pages}", font=font("manrope", 8), fill=DIM, anchor="ra")
        out.append(img)
    return out


def page_disks(snap: dict) -> list[Image.Image]:
    disks = snap.get("disks") or []
    per_page = 4
    pages = max(1, (len(disks) + per_page - 1) // per_page)
    out = []
    for p in range(pages):
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        if not disks:
            d.text((W / 2, 100), "no filesystems found", font=font("manrope", 10), fill=MUTED, anchor="ma")
            out.append(img)
            continue
        worst = max(disks, key=lambda x: x["pct"])
        d.text((7, 32), "DISK USAGE", font=font("orbitron", 8), fill=MUTED)
        d.text((W - 7, 32), f"worst {worst['pct']:.0f}%", font=font("orbitron", 8), fill=_sev_color(worst["pct"]), anchor="ra")
        d.line((5, 44, W - 5, 44), fill=PANEL_BORDER)
        y = 50
        for disk in disks[p * per_page:(p + 1) * per_page]:
            col = _sev_color(disk["pct"])
            d.text((7, y), _fit(d, disk["mount"], font("manrope", 11), 168), font=font("manrope", 11), fill=TEXT)
            d.text((W - 7, y), f"{disk['pct']:.0f}%", font=font("orbitron", 11), fill=col, anchor="ra")
            sub = f"{fmt_bytes(disk['free'])} free of {fmt_bytes(disk['total'])}"
            d.text((7, y + 15), sub, font=font("manrope", 8), fill=MUTED)
            _bar(d, 7, y + 29, W - 14, 7, disk["pct"], col)
            y += 43
        if pages > 1:
            d.text((W - 7, 213), f"{p + 1}/{pages}", font=font("manrope", 8), fill=DIM, anchor="ra")
        out.append(img)
    return out


def page_system(snap: dict) -> Image.Image:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    mem = snap["mem"]

    cpu = snap["cpu_pct"]
    cpu_val = f"{cpu:.0f}%" if cpu is not None else "--"
    cpu_col = GREEN if (cpu or 0) < 75 else AMBER if (cpu or 0) < 90 else RED
    _block(d, 32, "CPU", cpu_val, cpu_col, cpu or 0,
           f"{snap['cores']} cores · load {snap['load'][0]:.2f} {snap['load'][1]:.2f} {snap['load'][2]:.2f}")

    mem_col = _sev_color(mem["pct"], 80, 90)
    _block(d, 74, "MEMORY", f"{mem['pct']:.0f}%", mem_col, mem["pct"],
           f"{fmt_bytes(mem['used'])} used of {fmt_bytes(mem['total'])}")

    if mem["swap_total"] > 0:
        swap_col = _sev_color(mem["swap_pct"], 50, 80)
        _block(d, 116, "SWAP", f"{mem['swap_pct']:.0f}%", swap_col, mem["swap_pct"],
               f"{fmt_bytes(mem['swap_used'])} used of {fmt_bytes(mem['swap_total'])}")
    else:
        d.text((7, 116), "SWAP", font=font("orbitron", 8), fill=MUTED)
        d.text((W - 7, 115), "none", font=font("manrope", 10), fill=DIM, anchor="ra")

    # two small tiles: temperature + uptime
    ty = 158
    tw, th = 113, 34
    temp = snap.get("temp")
    if temp is not None:
        tcol = GREEN if temp < 75 else AMBER if temp < 85 else RED
        tval, tlab = f"{temp:.0f}°C", "TEMP"
    else:
        tcol, tval, tlab = DIM, "n/a", "TEMP"
    for i, (lab, val, col) in enumerate([
        (tlab, tval, tcol),
        ("UPTIME", fmt_uptime(snap["uptime"]), BLUE),
    ]):
        x = 5 + i * (tw + 4)
        d.rounded_rectangle((x, ty, x + tw, ty + th), radius=7, fill=PANEL, outline=PANEL_BORDER)
        d.text((x + 6, ty + 5), lab, font=font("manrope", 8), fill=MUTED)
        d.text((x + tw - 6, ty + 12), val, font=font("orbitron", 12), fill=col, anchor="ra")

    # network throughput
    ny = 198
    d.rounded_rectangle((5, ny, W - 5, ny + 25), radius=7, fill=PANEL, outline=PANEL_BORDER)
    d.text((11, ny + 8), "NET", font=font("manrope", 8), fill=MUTED)
    d.text((W - 11, ny + 7), f"↓ {fmt_rate(snap['net_rx'])}   ↑ {fmt_rate(snap['net_tx'])}",
           font=font("manrope", 10), fill=BLUE if (snap["net_rx"] + snap["net_tx"]) > 0 else DIM, anchor="ra")
    return img


def _block(d: ImageDraw.ImageDraw, y: int, label: str, value: str, col: tuple, pct: float, sub: str) -> None:
    d.text((7, y), label, font=font("orbitron", 8), fill=MUTED)
    d.text((W - 7, y - 1), value, font=font("orbitron", 12), fill=col, anchor="ra")
    _bar(d, 7, y + 16, W - 14, 7, pct, col)
    d.text((7, y + 26), _fit(d, sub, font("manrope", 8), W - 14), font=font("manrope", 8), fill=MUTED)


def render_pages(snap: dict, now: _dt.datetime | None = None) -> list[tuple[str, Image.Image]]:
    """Return all pages in rotation order as (name, image)."""
    now = now or _dt.datetime.now()
    named: list[tuple[str, Image.Image]] = [("overview", page_overview(snap))]
    for i, img in enumerate(page_kuma(snap)):
        named.append((f"kuma:{i}", img))
    for i, img in enumerate(page_docker(snap)):
        named.append((f"docker:{i}", img))
    for i, img in enumerate(page_disks(snap)):
        named.append((f"disk:{i}", img))
    named.append(("system", page_system(snap)))
    # draw shared frame on every page
    for idx, (name, img) in enumerate(named):
        d = ImageDraw.Draw(img)
        if name == "overview":
            title = "SERVER STATUS"
        elif name.startswith("kuma"):
            title = "UPTIME KUMA"
        elif name.startswith("docker"):
            title = "DOCKER"
        elif name.startswith("disk"):
            title = "DISK"
        else:
            title = "SYSTEM"
        _frame(d, title, now, idx, len(named))
    return named


def encode_jpeg(img: Image.Image, max_bytes: int = 60000) -> bytes:
    for quality in (90, 85, 80, 70, 60, 50):
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=quality, optimize=True, subsampling=2)
        data = buf.getvalue()
        if len(data) <= max_bytes:
            return data
    return data
