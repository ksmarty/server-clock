"""SmallTV Ultra image API client (same protocol TokenTV uses)."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
import uuid

DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
IMAGE_NAME = "tokentv.jpg"
PHOTO_THEME = 3


class ClockError(RuntimeError):
    pass


class UltraClock:
    def __init__(self, base_url: str, timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def request(self, path: str, data: bytes | None = None,
                headers: dict | None = None, expected_bytes: int | None = None) -> tuple[int, bytes]:
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers or {})
        try:
            with DIRECT_OPENER.open(req, timeout=self.timeout) as resp:
                if expected_bytes is not None:
                    body = resp.read(expected_bytes + 1)
                else:
                    body = resp.read()
                return resp.status, body
        except urllib.error.HTTPError as exc:
            raise ClockError(f"{path}: HTTP {exc.code}") from exc
        except Exception as exc:  # noqa: BLE001
            raise ClockError(f"{path}: {exc}") from exc

    def info(self) -> dict:
        _, raw = self.request("/v.json")
        return json.loads(raw)

    def capture(self) -> dict:
        try:
            _, raw = self.request("/app.json")
            theme = json.loads(raw).get("theme")
        except ClockError:
            theme = None
        _, raw = self.request("/album.json")
        album = json.loads(raw)
        return {"theme": theme, "autoplay": album.get("autoplay", 0), "i_i": album.get("i_i", 5)}

    def _set(self, query: str) -> str:
        _, body = self.request("/set?" + query)
        return body.decode("utf-8", errors="replace").strip()

    def prepare(self, original: dict) -> None:
        """Disable album slideshow and switch to the photo-album theme."""
        if original.get("autoplay"):
            self._set(f"i_i={int(original.get('i_i', 5))}&autoplay=0")
        if original.get("theme") != PHOTO_THEME:
            self._set(f"theme={PHOTO_THEME}")

    def restore(self, original: dict) -> None:
        try:
            self._set(f"i_i={int(original.get('i_i', 5))}&autoplay={int(original.get('autoplay', 0))}")
            if original.get("theme") is not None:
                self._set(f"theme={int(original['theme'])}")
        except ClockError:
            pass

    def push(self, jpeg: bytes) -> None:
        if not jpeg or len(jpeg) > 60000:
            raise ClockError(f"image too large for clock ({len(jpeg)} bytes)")
        boundary = "ServerClock" + uuid.uuid4().hex
        body = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{IMAGE_NAME}"\r\n'
            f'Content-Type: image/jpeg\r\n\r\n'
        ).encode() + jpeg + f"\r\n--{boundary}--\r\n".encode()
        status, answer = self.request(
            "/doUpload?dir=/image/", body,
            {"Content-Type": "multipart/form-data; boundary=" + boundary},
        )
        if status != 200:
            raise ClockError(f"upload HTTP {status}: {answer[:80]!r}")
        image_path = "/image/" + IMAGE_NAME
        _, saved = self.request(image_path, expected_bytes=len(jpeg))
        if saved != jpeg:
            raise ClockError("clock did not store the full image")
        # confirm the album theme is still selected, then point it at our picture
        try:
            _, raw = self.request("/app.json")
            theme = json.loads(raw).get("theme")
        except (ClockError, ValueError):
            theme = PHOTO_THEME
        if theme != PHOTO_THEME:
            self._set(f"theme={PHOTO_THEME}")
        answer = self._set("img=" + urllib.parse.quote("/image/" + IMAGE_NAME, safe=""))
        if answer.upper() == "FAIL":
            raise ClockError("clock refused /set?img")
