# Server Clock

A small always-on monitor for your Linux server that renders a single 240×240 dashboard screen and pushes it to a SmallTV Ultra clock using the same photo-album protocol as [TokenTV](https://github.com/click6067-ship-it/token-tv) (no firmware flashing, no cloud account, no Claude Code).

It runs as a single container on the server, reads host metrics from a read-only mount, talks to the local Docker Engine API and a public Uptime Kuma status page, and uploads a JPEG to the clock over your LAN.

## Screenshots

All states rendered from the same code with deterministic mock data (`python tools/readme_screenshots.py` regenerates them):

| All OK | Warning |
|:---:|:---:|
| ![All OK](docs/screenshots/all-ok.png) | ![Warning](docs/screenshots/warning.png) |
| Healthy host, every service up. | Amber thresholds: disk 81%, temperature 78°C; no services down. |

| Problem | Services down |
|:---:|:---:|
| ![Problem](docs/screenshots/problem.png) | ![Services down](docs/screenshots/services-down.png) |
| Red thresholds (memory 99%, disk 92%, temperature 87°C) with all services still up. | Kuma monitor outages, an unhealthy container, and an exited container. |

| Offline | Many services down |
|:---:|:---:|
| ![Offline](docs/screenshots/offline.png) | ![Many services down](docs/screenshots/many-down.png) |
| Uptime Kuma and Docker unreachable; no temperature sensor or swap (`n/a`). | More than six down: five rows plus `+4 more`, with the full count in the banner. |

| Swap instead of temperature | No temperature sensor |
|:---:|:---:|
| ![Swap fallback](docs/screenshots/swap-fallback.png) | ![No temperature sensor](docs/screenshots/no-sensors.png) |
| No temperature sensor: the fourth gauge shows swap usage instead. | No temperature sensor and no swap: `n/a`. |

## What it shows

Everything fits on **one screen** (refreshed every 5 s by default):

- **Header** — uptime with a clock icon on the left and the current time on the right (12-hour AM/PM by default; set `TIME_FORMAT=24h` for 24-hour time).
- **Status banner** — directly under the header: `ALL OK`, `WARNING`, `PROBLEM`, or `N SERVICES DOWN`.
- **Ring gauges** — four compact cards in one row, each with a thin icon-labelled ring and only the large value underneath: CPU usage, memory used, fullest disk, and temperature (or swap when no temperature sensor is present). Memory only turns amber above 95% (red above 98%); CPU warns at 75% / 90%, disk at 80% / 90% and temperature at 75°C / 85°C.
- **Down services only** — the lower panel lists only services that are currently down or unhealthy, from Uptime Kuma monitors and Docker containers, with Heroicons for Kuma checks vs. Docker containers. When everything is healthy it shows a single `ALL SERVICES UP` line (no separate "ALL UP" header) instead of a wall of green rows. If more than six services are down, it shows five plus `+N more`.

The screen is drawn at 4× resolution and downsampled (antialiased, area-averaged to avoid ringing) before JPEG encoding — this is still needed for smooth rings, rounded corners and icons; fonts do not change that. JPEGs are baseline 4:4:4 with all-ones quantization tables, so the 60 KB upload limit is met with near-lossless quality. Text is set in [Inter](https://rsms.me/inter/), and icons are 20×20 [Heroicons](https://heroicons.com) micro (solid) glyphs rendered at 20 px.

If Uptime Kuma or Docker is unreachable, it appears in the down-services panel as `offline` instead of crashing. Docker containers with the label `autostart.enable=true` (on the container or its image) are treated as intentionally shut down and are not counted as down or listed in the down-services panel. Missing temperature sensors or swap are handled gracefully.

## Quick start (simple Docker Compose)

Create a `compose.yaml` next to a `.env` file:

```yaml
services:
  server-clock:
    image: ghcr.io/ksmarty/server-clock:latest
    restart: unless-stopped
    env_file: .env
    environment:
      HOST_ROOT: /host
      DOCKER_SOCK: /var/run/docker.sock
    volumes:
      - /:/host:ro
      - /var/run/docker.sock:/var/run/docker.sock:ro
    extra_hosts:
      - "host.docker.internal:host-gateway"
```

```bash
cat > .env <<'EOF'
CLOCK_URL=http://clock.local
KUMA_URL=http://host.docker.internal:3001
TZ=America/New_York
EOF
docker compose up -d
docker compose logs -f server-clock
```

Replace `clock.local` with your clock's hostname or LAN address (no other variable is required; see [Configuration](#configuration)).

### Compose files in this repo

| File | Use it for |
|---|---|
| [`compose.ghcr.yaml`](compose.ghcr.yaml) | **Recommended.** Runs the published multi-arch image (`linux/amd64` + `linux/arm64`) from `ghcr.io/ksmarty/server-clock`; no build needed on the server. `docker compose -f compose.ghcr.yaml up -d` |
| [`docker-compose.yml`](docker-compose.yml) | Builds the image from this checkout (`docker compose up -d --build`), for local development or modified source. |

Both read `.env` and expose the same environment variables. Pin a published release with `SERVER_CLOCK_TAG=0.1.1` (or `0.1`) for `compose.ghcr.yaml`; the image also carries `latest`, branch, semver and full SHA tags.

`cp .env.example .env`, edit it, then run `docker compose -f compose.ghcr.yaml up -d`. `./install.sh` wraps those steps (checks Docker and Compose, creates `.env` on first run, pulls and starts the container, prints recent logs); run `COMPOSE_FILE=docker-compose.yml ./install.sh` to build locally instead.

Stop with `docker compose down`. With `RESTORE_ON_EXIT=true` (default) the app restores the clock's previous theme and album settings on SIGTERM.

The container needs:

- a read-only bind mount of the host root at `/host` (for `/proc`, `/sys`, hostname and filesystem usage);
- a read-only bind mount of the Docker socket (for the Docker Engine API — no Docker CLI is installed in the image);
- network access to the clock and to Uptime Kuma.

It exposes no ports, runs with a read-only root filesystem and `no-new-privileges`, and needs no Kuma credentials or API tokens.

## Configuration

Every deployment-specific value is an environment variable; see `.env.example` for commented descriptions. Compose reads `.env` next to `docker-compose.yml` and interpolates `${VAR:-default}`.

| Variable | Default | Meaning |
|---|---|---|
| `CLOCK_URL` | `http://clock.local` in compose; **required** by the app | SmallTV Ultra base URL (e.g. `http://clock.local` or a LAN address) |
| `KUMA_URL` | `http://localhost:3001` | Uptime Kuma base URL |
| `KUMA_PAGE` | `main` | Public status page slug |
| `TZ` | `UTC` (in the container/Compose) | IANA timezone for the clock header, e.g. `America/New_York` |
| `TIME_FORMAT` | `12h` | Clock time format: `12h` (AM/PM) or `24h` (also accepts `12` and `24`) |
| `PAGE_INTERVAL` | `5` | Seconds between screen refreshes |
| `CLOCK_TIMEOUT` | `10` | HTTP timeout in seconds for clock calls |
| `RESTORE_ON_EXIT` | `true` | Restore clock theme/album when the container stops |
| `LOG_LEVEL` | `INFO` | Logging verbosity |
| `HOST_ROOT` | `/host` | Where the host root is mounted inside the container |
| `DOCKER_SOCK` | `/var/run/docker.sock` | Docker Engine socket path inside the container |
| `DOCKER_SOCK_PATH` | `/var/run/docker.sock` | Compose-only: Docker socket path on the host |

Notes:

- `TZ` accepts any IANA zone name (for example `America/New_York`, `Europe/London`, or `UTC`). The image includes the timezone database, so no host `/etc/localtime` mount is needed. If `TZ` is unset when running outside Compose, the host's local time is used.
- Inside a container, `KUMA_URL=http://host.docker.internal:3001` reaches a Kuma instance on the same host when the service is not on the Compose network (the compose file maps `host.docker.internal` to the host gateway).
- `KUMA_URL` can also point at a container/service name on a shared Docker network.

### Uptime Kuma setup

The clock reads the **public** Uptime Kuma status page:

- `GET /api/status-page/<KUMA_PAGE>`
- `GET /api/status-page/heartbeat/<KUMA_PAGE>`

Make sure the status page is published and has monitors assigned (**Status Pages → your page → Edit → Add monitors**). No login or API token is needed. If the page has no monitors assigned, no Kuma services appear in the down-services panel until you add them. Use a different slug with `KUMA_PAGE`.

## Running from source / preview

Requires Python 3.10+ and Pillow (`pip install "pillow>=11,<13"`).

```bash
CLOCK_URL=http://clock.local KUMA_URL=http://localhost:3001 python app.py
python app.py --preview preview/        # render the sample screen, no hardware needed
python app.py --preview-live preview/   # render live host metrics (needs HOST_ROOT/DOCKER_SOCK)
```

`preview/` is git-ignored.

## How it talks to the clock

Same sequence TokenTV uses for the SmallTV Ultra (verified family: firmware `Ultra-V9.0.54`):

1. Read `/v.json`, `/app.json`, `/album.json` and remember the current theme / autoplay settings.
2. Disable album slideshow (`/set?i_i=…&autoplay=0`) and switch to theme 3 (Photo Album).
3. Upload `tokentv.jpg` via `POST /doUpload?dir=/image/` (JPEG ≤ 60 000 bytes, 240×240).
4. Read back `/image/tokentv.jpg` and verify the bytes match.
5. Point the display at it with `/set?img=%2Fimage%2Ftokentv.jpg`.

The app only writes an image into the clock's photo album and restores the previous theme on shutdown.

## Device phone-home notes

Static analysis of the latest public SmallTV-Ultra firmware (V9.0.50) found only these external services:

- `ntp.aliyun.com` — NTP time sync
- `api.open-meteo.com` and `api.openweathermap.org` — weather data, used only when a weather theme is active
- the clock's own setup access point (no public domain)

No telemetry, over-the-air update, MQTT, analytics, or unknown cloud domains were present. In Photo Album mode (what this project uses) the device does not call the weather APIs; only NTP time sync remains. If you want to verify on your own network, capture traffic for the clock's address on your router or with `tcpdump`.

## Development

```bash
python -m compileall -q app.py collector.py render.py device.py tools tests
python tests/test_smoke.py
python tools/readme_screenshots.py   # regenerate docs/screenshots/ for the README
```

CI runs the smoke tests, a guard that no IPv4 literals are committed, and a clean Docker build of the image.

## Versioning and releases

Versioning is automatic and follows the other `ksmarty` repos:

1. Every push to `main` runs **Auto version**, which bumps the patch version in [`VERSION`](VERSION), commits it as `chore: release vX.Y.Z [skip version]`, creates an annotated tag `vX.Y.Z` listing the commits since the previous release, and pushes both.
2. It then dispatches **Publish image** (`version=X.Y.Z`) and **Release** (`tag=vX.Y.Z`), because pushes made with `GITHUB_TOKEN` do not trigger other workflows. **Publish image** pushes `ghcr.io/ksmarty/server-clock` tags `X.Y.Z`, `X.Y`, `latest` and the full commit SHA for `linux/amd64` and `linux/arm64`; **Release** creates the GitHub Release from the annotated tag.

To make a minor or major release, edit `VERSION` yourself (for example `0.2.0`) and push with `[skip version]` in the commit message; the auto-bump is skipped, and you then tag `v0.2.0` by hand — the tag push runs **Publish image** and **Release** directly. No PAT or repository secret is needed: workflows use the built-in `GITHUB_TOKEN`.

## License

MIT — see [LICENSE](LICENSE). Fonts under `fonts/` are [Inter](https://rsms.me/inter/) under the SIL Open Font License 1.1 (see `fonts/inter-LICENSE.txt`). Icons under `icons/` are from [Heroicons](https://github.com/tailwindlabs/heroicons) under the MIT license (see [`icons/LICENSE`](icons/LICENSE)).
