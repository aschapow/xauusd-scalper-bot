#!/usr/bin/env bash
# =============================================================================
#  start.sh - Startet MT5-Brücke + Bot mit einem Befehl (macOS)
#
#    bash start.sh          # Brücke im Hintergrund, Bot mit Live-Dashboard
#    bash start.sh --sim    # Nur Bot im Simulator (ohne MT5)
#    bash start.sh --test   # Einzelner Test-Trade (BUY 0.01 Lot, 3 Minuten, dann schließen)
#                           # weitere Optionen: --test --side SELL --minutes 1
#    bash start.sh --nacht  # Nachtbetrieb: Mac bleibt wach, Bot + Brücke starten nach
#                           # Absturz / Verbindungsabbruch automatisch neu
#
#  Strg+C beendet den Bot UND die Brücke.
# =============================================================================
set -uo pipefail

cd "$(dirname "$0")"
mkdir -p logs

green() { printf "\033[1;32m%s\033[0m\n" "$*"; }
yellow() { printf "\033[1;33m%s\033[0m\n" "$*"; }
red() { printf "\033[1;31m%s\033[0m\n" "$*"; }

if [ ! -x .venv/bin/python ]; then
    red "Noch nicht eingerichtet - bitte zuerst ausführen:  bash setup_mac.sh"
    exit 1
fi

MODE="bot"
if [ "${1:-}" = "--sim" ]; then
    MT5_BACKEND=sim exec .venv/bin/python main.py
elif [ "${1:-}" = "--test" ]; then
    MODE="test"
    shift
elif [ "${1:-}" = "--nacht" ] || [ "${1:-}" = "--overnight" ]; then
    MODE="nacht"
    shift
fi

if [ ! -f .mt5_paths ]; then
    red "MT5-Pfade fehlen - bitte zuerst ausführen:  bash setup_mac.sh"
    exit 1
fi
# shellcheck disable=SC1091
source .mt5_paths
export WINEPREFIX WINEDEBUG=-all PYTHONIOENCODING=utf-8 PYTHONUNBUFFERED=1

PORT="$(grep -E '^BRIDGE_PORT=' .env 2>/dev/null | cut -d= -f2 | tr -d '[:space:]')"
PORT="${PORT:-18813}"

port_open() { nc -z 127.0.0.1 "$PORT" >/dev/null 2>&1; }

BRIDGE_PID=""
STOP=0
stop_bridge() {
    if [ -n "$BRIDGE_PID" ]; then
        yellow "Beende MT5-Brücke ..."
        pkill -P "$BRIDGE_PID" 2>/dev/null || true
        kill "$BRIDGE_PID" 2>/dev/null || true
        BRIDGE_PID=""
    fi
}
trap stop_bridge EXIT
trap 'STOP=1' INT TERM

start_bridge() {
    if port_open; then
        yellow "Brücke läuft bereits auf Port $PORT - verwende sie."
        return 0
    fi
    # Windows-Pfad zum Terminal (C:\...) für mt5.initialize(path=...)
    BRIDGE_ARGS=(serve --port "$PORT")
    if [ -n "${TERMINAL_EXE:-}" ] && [ -f "$TERMINAL_EXE" ]; then
        WIN_TERMINAL="C:${TERMINAL_EXE#"$WINEPREFIX/drive_c"}"
        WIN_TERMINAL="${WIN_TERMINAL//\//\\}"
        BRIDGE_ARGS+=(--path "$WIN_TERMINAL")
    fi

    green "Starte MT5-Brücke (Log: logs/bridge.log) ..."
    "$WINE" "$WINE_PY" mt5_bridge.py "${BRIDGE_ARGS[@]}" > logs/bridge.log 2>&1 &
    BRIDGE_PID=$!

    for _ in $(seq 1 90); do
        if port_open; then break; fi
        if ! kill -0 "$BRIDGE_PID" 2>/dev/null; then
            red "Die Brücke wurde beendet. Ausgabe:"
            cat logs/bridge.log
            yellow "Ist MetaTrader 5 geöffnet und im Demo-Konto eingeloggt? 'Algo-Handel' eingeschaltet?"
            BRIDGE_PID=""
            return 1
        fi
        sleep 1
    done
    if ! port_open; then
        red "Brücke nach 90 s nicht erreichbar. Ausgabe:"
        cat logs/bridge.log
        stop_bridge
        return 1
    fi
    green "Brücke bereit:"
    grep -E "MT5 verbunden|Lausche" logs/bridge.log || true
}

if [ "$MODE" = "test" ]; then
    start_bridge || exit 1
    MT5_BACKEND=socket .venv/bin/python test_trade.py ${@+"$@"}
    exit $?
fi

# Mac wach halten, solange dieses Skript läuft (Ruhezustand verhindern)
if command -v caffeinate >/dev/null 2>&1; then
    caffeinate -ims -w $$ >/dev/null 2>&1 &
fi

if [ "$MODE" != "nacht" ]; then
    start_bridge || exit 1
    MT5_BACKEND=socket .venv/bin/python main.py
    exit $?
fi

# --- Nachtbetrieb: automatischer Neustart ---------------------------------------
green "Nachtbetrieb: Mac bleibt wach, automatischer Neustart aktiv. Beenden mit Strg+C."
yellow "Wichtig: Netzteil anschließen und den Laptop-Deckel OFFEN lassen."
RESTARTS=0
while [ "$STOP" -eq 0 ]; do
    if ! start_bridge; then
        [ "$STOP" -eq 1 ] && break
        yellow "Neuer Versuch in 30 s ..."
        sleep 30
        continue
    fi
    MT5_BACKEND=socket .venv/bin/python main.py
    RC=$?
    if [ "$STOP" -eq 1 ] || [ "$RC" -eq 0 ]; then
        break
    fi
    RESTARTS=$((RESTARTS + 1))
    red "Bot beendet (Code $RC) - Neustart $RESTARTS in 15 s ... (Strg+C zum Abbrechen)"
    echo "$(date '+%Y-%m-%d %H:%M:%S') Neustart $RESTARTS nach Code $RC" >> logs/restarts.log
    stop_bridge
    sleep 15
done
