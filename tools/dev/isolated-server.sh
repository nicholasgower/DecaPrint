#!/usr/bin/env bash
#
# Start or stop a throwaway DecaPrint server for manual UI checks.
#
# Copies .github/ci/e2econfig into an isolated basedir and runs
# "python -m octoprint -b <basedir> serve --host 127.0.0.1 --port <port>".
# The instance has the virtual printer enabled, CSRF and the rate limiter
# disabled, and the admin/test account from the e2e fixtures.
#
# State is recorded in <basedir>/.server.json; --stop reads it and terminates
# exactly that process. The script refuses to reuse a listening port or to
# delete a directory it did not create.
#
# Usage:
#   tools/dev/isolated-server.sh --port 5101
#   tools/dev/isolated-server.sh --port 5101 --stop
#
set -euo pipefail

PORT=5101
BASEDIR=""
PYTHON="${PYTHON:-python3}"
STOP=0
KEEP=0

while [ $# -gt 0 ]; do
    case "$1" in
        --port) PORT="$2"; shift 2 ;;
        --basedir) BASEDIR="$2"; shift 2 ;;
        --python) PYTHON="$2"; shift 2 ;;
        --stop) STOP=1; shift ;;
        --keep) KEEP=1; shift ;;
        -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
if [ -z "$BASEDIR" ]; then
    BASEDIR="${TMPDIR:-/tmp}/decaprint-isolated/port-$PORT"
fi
STATE="$BASEDIR/.server.json"

port_in_use() {
    (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null && return 0
    return 1
}

if [ "$STOP" -eq 1 ]; then
    if [ ! -f "$STATE" ]; then
        echo "No server state at $STATE; nothing to stop." >&2
        exit 1
    fi
    pid="$("$PYTHON" -c 'import json,sys;print(json.load(open(sys.argv[1]))["pid"])' "$STATE")"
    if kill -0 "$pid" 2>/dev/null; then
        kill "$pid" 2>/dev/null || true
        for _ in $(seq 1 20); do
            kill -0 "$pid" 2>/dev/null || break
            sleep 0.5
        done
        kill -9 "$pid" 2>/dev/null || true
    fi
    if [ "$KEEP" -eq 0 ]; then
        rm -rf "$BASEDIR"
    fi
    echo "stopped pid=$pid port=$PORT"
    exit 0
fi

if port_in_use; then
    echo "Port $PORT is already in use; choose another port or stop that process." >&2
    exit 1
fi
if [ -f "$STATE" ]; then
    pid="$("$PYTHON" -c 'import json,sys;print(json.load(open(sys.argv[1]))["pid"])' "$STATE")"
    if kill -0 "$pid" 2>/dev/null; then
        echo "A server is already running for this basedir (pid $pid). Use --stop first." >&2
        exit 1
    fi
    rm -f "$STATE"
fi
if [ -d "$BASEDIR" ] && [ -n "$(ls -A "$BASEDIR" 2>/dev/null || true)" ] && [ ! -f "$STATE" ]; then
    echo "$BASEDIR is not empty and was not created by this script; refusing to touch it." >&2
    exit 1
fi

mkdir -p "$BASEDIR"
cp -R "$REPO/.github/ci/e2econfig/." "$BASEDIR/"

export PYTHONPATH="$REPO/src"
"$PYTHON" -m octoprint -b "$BASEDIR" serve --host 127.0.0.1 --port "$PORT" \
    >"$BASEDIR/server.out.log" 2>"$BASEDIR/server.err.log" &
pid=$!

ready=0
for _ in $(seq 1 60); do
    sleep 1
    if ! kill -0 "$pid" 2>/dev/null; then
        break
    fi
    if curl -fsS "http://127.0.0.1:$PORT/online.txt" >/dev/null 2>&1 \
        || curl -fsS "http://127.0.0.1:$PORT/" >/dev/null 2>&1; then
        ready=1
        break
    fi
done

if [ "$ready" -ne 1 ]; then
    kill "$pid" 2>/dev/null || true
    tail -n 20 "$BASEDIR/server.err.log" >&2 || true
    echo "Server did not become ready; see $BASEDIR/server.out.log" >&2
    exit 1
fi

cat >"$STATE" <<EOF
{"pid": $pid, "port": $PORT, "basedir": "$BASEDIR", "url": "http://127.0.0.1:$PORT", "username": "admin", "password": "test"}
EOF

echo "serving http://127.0.0.1:$PORT  (admin / test)  basedir=$BASEDIR  pid=$pid"
