# Server Clock

A small always-on monitor for your Linux server that renders 240×240 dashboard pages and pushes them to a SmallTV Ultra clock using the same photo-album protocol as [TokenTV](https://github.com/click6067-ship-it/token-tv) (no firmware flashing, no cloud account, no Claude Code).

It runs as a single container on the server, reads host metrics from a read-only mount, talks to the local Docker Engine API and a public Uptime Kuma status page, and uploads a JPEG to the clock over your LAN.

## Pages (rotate every 10 s by default)

| Page | Contents |
|---|---|
| **Server status** | Overall OK / WARNING / PROBLEM banner, hostname, uptime, at-a-glance tiles for Kuma, Docker, worst disk, CPU, memory, temperature |
| **Uptime Kuma** | Every monitor on the public status page: state dot, 24 h uptime %, DOWN highlighted; paginated 8 per page |
| **Docker** | Running/total count, problems highlighted first (exited, unhealthy, restarting), status per container; paginated 8 per page |
| **Disk** | Each real host filesystem: mount point, % used, free/total, colour-coded bar; paginated 4 per page |
| **System** | CPU % with load averages, memory, swap, temperature, uptime, network throughput (↓/↑) |

If Uptime Kuma or Docker is unreachable, its page shows an UNAVAILABLE error instead of crashing. Missing temperature sensors or swap are handled gracefully.

## Quick start (Docker Compose)

```bash
cp .env.example .env
$EDITOR .env          # point CLOCK_URL at your clock and KUMA_URL at Uptime Kuma
docker compose up -d
docker compose logs -f server-clock
```

The published multi-arch image (`linux/amd64` + `linux/arm64`) lives at `ghcr.io/ksmarty/server-clock`:

```bash
docker pull ghcr.io/ksmarty/server-clock:latest
```

To build from this checkout instead of pulling, comment `image:` in `docker-compose.yml` and uncomment `build: .`.

`./install.sh` wraps the same steps: it checks Docker and Compose, creates `.env` from the example on first run, starts the container and prints recent logs.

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
| `PAGE_INTERVAL` | `10` | Seconds per page |
| `PAGES` | *(all)* | Comma-separated subset of pages: `overview,kuma,docker,disk,system` |
| `CLOCK_TIMEOUT` | `10` | HTTP timeout in seconds for clock calls |
| `RESTORE_ON_EXIT` | `true` | Restore clock theme/album when the container stops |
| `LOG_LEVEL` | `INFO` | Logging verbosity |
| `HOST_ROOT` | `/host` | Where the host root is mounted inside the container |
| `DOCKER_SOCK` | `/var/run/docker.sock` | Docker Engine socket path inside the container |
| `DOCKER_SOCK_PATH` | `/var/run/docker.sock` | Compose-only: Docker socket path on the host |

Notes:

- Inside a container, `KUMA_URL=http://host.docker.internal:3001` reaches a Kuma instance on the same host when the service is not on the Compose network (the compose file maps `host.docker.internal` to the host gateway).
- `KUMA_URL` can also point at a container/service name on a shared Docker network.

### Uptime Kuma setup

The clock reads the **public** Uptime Kuma status page:

- `GET /api/status-page/<KUMA_PAGE>`
- `GET /api/status-page/heartbeat/<KUMA_PAGE>`

Make sure the status page is published and has monitors assigned (**Status Pages → your page → Edit → Add monitors**). No login or API token is needed. If the page has no monitors, the Kuma page shows "No monitors yet". Use a different slug with `KUMA_PAGE`.

## Running from source / preview

Requires Python 3.10+ and Pillow (`pip install "pillow>=11,<13"`).

```bash
CLOCK_URL=http://clock.local KUMA_URL=http://localhost:3001 python app.py
python app.py --preview preview/        # render sample pages + contact sheet, no hardware needed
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
python -m compileall -q app.py collector.py render.py device.py
python tests/test_smoke.py
```

CI runs the smoke tests, a guard that no IPv4 literals are committed, and a clean Docker build of the image.

## License

MIT — see [LICENSE](LICENSE). Fonts under `fonts/` are redistributed under their own OFL licenses (see the license files beside them).
