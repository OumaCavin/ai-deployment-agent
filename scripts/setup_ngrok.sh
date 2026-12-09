#!/usr/bin/env bash
# A public address for the local workload.
#
# The local path reaches the application through a tunnel on this machine,
# and that address is only reachable here. An ngrok tunnel carries the same
# port to the internet, so a colleague without access to this machine can
# open the application.
#
# The script is safe to run more than once: a tunnel that is already open is
# reported and kept. The authtoken of ngrok is never written into this
# repository and never printed. It lives in the configuration of ngrok or in
# the environment of the operator.

set -euo pipefail

PORT="${PORT:-8080}"
API_PORT="${API_PORT:-4040}"
STATE_DIR="${STATE_DIR:-${HOME}/.deploy-agent/ngrok}"
LOG_FILE="${STATE_DIR}/ngrok.log"
PID_FILE="${STATE_DIR}/ngrok.pid"

usage() {
  cat <<'USAGE'
usage: setup_ngrok.sh [--stop] [--port PORT]

  --stop         stop the tunnel that is open and remove its state
  --port PORT    the port to carry to the internet (default: 8080)
USAGE
}

stop_requested=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --stop) stop_requested=1; shift ;;
    --port) PORT="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *)
      echo "error: unknown argument $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

# The public address of a tunnel that forwards to the port. It is read from
# the local API of ngrok, which answers on the loopback interface only and
# holds no credential.
public_address() {
  python3 - "${API_PORT}" "${PORT}" 2>/dev/null <<'PY' || true
import json
import sys
import urllib.request

api_port, local_port = sys.argv[1], sys.argv[2]
try:
    with urllib.request.urlopen(
        f"http://127.0.0.1:{api_port}/api/tunnels", timeout=3
    ) as response:
        payload = json.load(response)
except Exception:
    raise SystemExit(0)

for tunnel in payload.get("tunnels", []):
    config = tunnel.get("config") or {}
    if not str(config.get("addr", "")).endswith(f":{local_port}"):
        continue
    address = str(tunnel.get("public_url", ""))
    if address.startswith("http"):
        print(address)
        raise SystemExit(0)
PY
}

tunnel_pid() {
  [ -f "${PID_FILE}" ] || return 1
  local pid
  pid="$(cat "${PID_FILE}" 2>/dev/null || true)"
  [ -n "${pid}" ] || return 1
  kill -0 "${pid}" 2>/dev/null || return 1
  echo "${pid}"
}

if [ "${stop_requested}" -eq 1 ]; then
  if pid="$(tunnel_pid)"; then
    echo "==> stopping the tunnel on port ${PORT}"
    kill "${pid}" 2>/dev/null || true
  else
    echo "==> no tunnel is open on port ${PORT}"
  fi
  rm -f "${PID_FILE}"
  exit 0
fi

# Stop before anything is started when a tool is missing, and say how to get
# it. A half started tunnel is harder to recover from than a clean refusal.
require() {
  local program="$1"
  shift
  if command -v "${program}" >/dev/null 2>&1; then
    return 0
  fi
  # A tool that is installed but is not on the PATH is a mistake of the
  # shell and not a missing tool, so it is named as such.
  local candidate
  for candidate in "$HOME/.local/bin/${program}" "$HOME/bin/${program}"; do
    if [ -x "${candidate}" ]; then
      echo "error: ${program} is installed at ${candidate} but is not on the PATH." >&2
      echo "       add it with: export PATH=\"$(dirname "${candidate}")\":\$PATH" >&2
      echo "       and put that line in your shell profile to keep it." >&2
      exit 1
    fi
  done
  echo "error: ${program} is not installed." >&2
  echo "       install it with:" >&2
  for line in "$@"; do
    echo "           ${line}" >&2
  done
  exit 1
}

require ngrok \
  "Create a free account at https://dashboard.ngrok.com" \
  "Linux:   curl -s https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-linux-amd64.zip -o /tmp/ngrok.zip" \
  "         unzip -q /tmp/ngrok.zip -d \$HOME/.local/bin && chmod +x \$HOME/.local/bin/ngrok" \
  "         export PATH=\"\$HOME/.local/bin:\$PATH\"  (put it in your shell profile to keep it)" \
  "         or with root: sudo unzip -q /tmp/ngrok.zip -d /usr/local/bin" \
  "macOS:   brew install ngrok" \
  "Windows: winget install ngrok.ngrok"

# The authtoken lives in the configuration of ngrok or in the environment.
# It is never printed and never stored in this repository.
if [ -z "${NGROK_AUTHTOKEN:-}" ] && ! ngrok config check >/dev/null 2>&1; then
  echo "error: ngrok has no authtoken." >&2
  echo "       create a free account at https://dashboard.ngrok.com and run:" >&2
  echo "           ngrok config add-authtoken <your token>" >&2
  echo "       or set NGROK_AUTHTOKEN in the environment." >&2
  exit 1
fi

mkdir -p "${STATE_DIR}"

if pid="$(tunnel_pid)"; then
  address="$(public_address)"
  if [ -n "${address}" ]; then
    echo "==> a tunnel is already open on port ${PORT}"
    echo
    echo "The application is reachable at:"
    echo
    echo "    ${address}"
    echo
    echo "Read the address at any time with: deploy-agent public-url"
    echo
    echo "Stop it with: ./scripts/setup_ngrok.sh --stop"
    exit 0
  fi
  echo "==> a tunnel is running but reports no address, restarting it"
  kill "${pid}" 2>/dev/null || true
  rm -f "${PID_FILE}"
fi

echo "==> starting the tunnel to port ${PORT}"
if [ -n "${NGROK_AUTHTOKEN:-}" ]; then
  nohup ngrok http --authtoken "${NGROK_AUTHTOKEN}" --log=stdout "${PORT}" \
    >"${LOG_FILE}" 2>&1 &
else
  nohup ngrok http --log=stdout "${PORT}" >"${LOG_FILE}" 2>&1 &
fi
echo $! > "${PID_FILE}"

address=""
for _ in $(seq 1 30); do
  address="$(public_address)"
  if [ -n "${address}" ]; then
    break
  fi
  sleep 1
done

if [ -z "${address}" ]; then
  echo "error: the tunnel did not report a public address." >&2
  echo "       read ${LOG_FILE} for the reason." >&2
  exit 1
fi

echo
echo "The application is reachable at:"
echo
echo "    ${address}"
echo
echo "Read the address at any time with: deploy-agent public-url"
echo
echo "The tunnel forwards the port of the agent, so it answers only while the"
echo "deployment does. Stop it with: ./scripts/setup_ngrok.sh --stop"
