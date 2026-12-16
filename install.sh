#!/usr/bin/env bash
# Build and start the server-clock monitor container.
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v docker >/dev/null 2>&1; then
  cat <<'EOF'
Docker is not installed on this machine.

On Ubuntu Server 22.04:
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER"
Then log out and back in (or run `newgrp docker`) and re-run ./install.sh
EOF
  exit 1
fi

# Default to the prebuilt GHCR image (no build tools needed on the server).
# Build from this checkout instead with: COMPOSE_FILE=docker-compose.yml ./install.sh
COMPOSE_FILE="${COMPOSE_FILE:-compose.ghcr.yaml}"
if [ ! -f "$COMPOSE_FILE" ]; then
  echo "Compose file not found: $COMPOSE_FILE"
  exit 1
fi

if ! docker info >/dev/null 2>&1; then
  echo "Cannot talk to the Docker daemon. Run with sudo, or add your user to the 'docker' group:"
  echo "  sudo usermod -aG docker \"\$USER\" && newgrp docker"
  exit 1
fi

if docker compose version >/dev/null 2>&1; then
  COMPOSE=(docker compose -f "$COMPOSE_FILE")
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE=(docker-compose -f "$COMPOSE_FILE")
else
  echo "Docker Compose plugin is missing. Install it with: sudo apt-get install -y docker-compose-plugin"
  exit 1
fi

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from .env.example."
  if grep -q '^CLOCK_URL=http://clock.local$' .env; then
    echo
    echo "Edit .env and set CLOCK_URL (and KUMA_URL) before starting:"
    echo "  CLOCK_URL=http://<clock-host>"
    echo "  KUMA_URL=http://host.docker.internal:3001"
    echo
    echo "Then re-run ./install.sh"
    exit 1
  fi
fi

"${COMPOSE[@]}" up -d --remove-orphans
sleep 4
echo "--- recent logs ---"
"${COMPOSE[@]}" logs --tail=25 server-clock || true
echo
echo "Running. Useful commands:"
echo "  ${COMPOSE[*]} logs -f server-clock     # follow logs"
echo "  ${COMPOSE[*]} restart server-clock    # restart"
echo "  ${COMPOSE[*]} down                    # stop (restores clock theme/album if RESTORE_ON_EXIT=true)"
