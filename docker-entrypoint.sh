#!/bin/sh
# First boot on a fresh Railway volume: restore the bundle exported from the
# Actions state cache, then let the bot own /data for the rest of its life.
set -eu

DATA_DIR="${DATA_DIR:-/data}"
mkdir -p "$DATA_DIR/sessions" "$DATA_DIR/logs"

count_sessions() {
    find "$DATA_DIR/sessions" -name '*.session' 2>/dev/null | wc -l
}

if [ ! -f "$DATA_DIR/.seeded" ] && [ -d /app/seed ]; then
    cp -a /app/seed/. "$DATA_DIR"/
    echo "state: restored $(count_sessions) sessions from the migration bundle"
fi
touch "$DATA_DIR/.seeded"

# Same secrets the Actions workflow uses. On Railway they are only a fallback
# for a volume that came up empty; the bundle above wins.
if [ -n "${SESSIONS_B64:-}" ] && [ "$(count_sessions)" -eq 0 ]; then
    echo "$SESSIONS_B64" | base64 -d > /tmp/sessions.tar.gz
    tar -xzf /tmp/sessions.tar.gz -C "$DATA_DIR/sessions"
    rm -f /tmp/sessions.tar.gz
    echo "state: seeded $(count_sessions) sessions from SESSIONS_B64"
fi

if [ -n "${EXTRA_SESSIONS_B64:-}" ]; then
    echo "$EXTRA_SESSIONS_B64" | base64 -d > /tmp/extra.tar.gz
    mkdir -p /tmp/extra
    tar -xzf /tmp/extra.tar.gz -C /tmp/extra
    cp -n /tmp/extra/*.session "$DATA_DIR/sessions/" 2>/dev/null || true
    rm -rf /tmp/extra /tmp/extra.tar.gz
fi

# The repo stays the source of truth for operator grants and the lifetime list.
# grants.apply() is idempotent, so a fresh copy on every boot is harmless.
if [ -f /app/grants.json ]; then
    cp -f /app/grants.json "$DATA_DIR/grants.json"
fi
if [ -f /app/forever.json ]; then
    cp -f /app/forever.json "$DATA_DIR/forever.json"
fi

echo "state: $(count_sessions) sessions, $(du -sh "$DATA_DIR" | cut -f1) on disk in $DATA_DIR"
exec python /app/main.py
