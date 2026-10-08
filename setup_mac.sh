#!/usr/bin/env bash
# =============================================================================
#  setup_mac.sh - Einmalige, automatische Einrichtung auf macOS
#
#    bash setup_mac.sh
#
#  1. Python-Umgebung (.venv) + Pakete für den Bot
#  2. Wine + Prefix der MetaTrader-5-App finden
#  3. Windows-Python 3.11 in den MT5-Prefix installieren (still, ohne Klicks)
#  4. MetaTrader5-Paket im Windows-Python installieren
#  5. Gefundene Pfade in .mt5_paths speichern (für start.sh)
#
#  Überschreibbar per Umgebungsvariable: WINE=..., WINEPREFIX=...
# =============================================================================
set -euo pipefail

cd "$(dirname "$0")"
PROJECT_DIR="$(pwd)"
PY_VERSION="3.11.9"
PY_INSTALLER="python-${PY_VERSION}-amd64.exe"
PY_URL="https://www.python.org/ftp/python/${PY_VERSION}/${PY_INSTALLER}"

green() { printf "\033[1;32m%s\033[0m\n" "$*"; }
yellow() { printf "\033[1;33m%s\033[0m\n" "$*"; }
red() { printf "\033[1;31m%s\033[0m\n" "$*"; }
step() { printf "\n\033[1;36m==> %s\033[0m\n" "$*"; }

# -----------------------------------------------------------------------------
step "1/5  Python für den Bot prüfen"
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
    red "python3 (>= 3.9) fehlt."
    yellow "Starte die Installation der Apple Command Line Tools ..."
    xcode-select --install 2>/dev/null || true
    yellow "Bitte im aufgehenden Fenster auf 'Installieren' klicken und danach"
    yellow "dieses Skript erneut starten:  bash setup_mac.sh"
    exit 1
fi
green "OK: $(python3 --version)"

step "2/5  Virtuelle Umgebung + Pakete installieren"
if [ ! -d .venv ]; then
    python3 -m venv .venv
fi
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt
green "OK: Pakete installiert"

if [ ! -f .env ]; then
    cp .env.example .env
    yellow "Hinweis: .env aus Vorlage erstellt - Zugangsdaten (MT5_LOGIN/PASSWORD/SERVER) eintragen!"
fi

# -----------------------------------------------------------------------------
step "3/5  MetaTrader 5 / Wine suchen"
MT5_APP="/Applications/MetaTrader 5.app"
if [ -z "${WINE:-}" ]; then
    for cand in \
        "$MT5_APP/Contents/SharedSupport/wine/bin/wine64" \
        "$MT5_APP/Contents/SharedSupport/wine/bin/wine" \
        "$HOME/Applications/MetaTrader 5.app/Contents/SharedSupport/wine/bin/wine64" \
        "$HOME/Applications/MetaTrader 5.app/Contents/SharedSupport/wine/bin/wine" \
        "$(command -v wine64 2>/dev/null || true)" \
        "$(command -v wine 2>/dev/null || true)"; do
        if [ -n "$cand" ] && [ -x "$cand" ]; then WINE="$cand"; break; fi
    done
fi
if [ -z "${WINE:-}" ]; then
    red "Kein Wine gefunden. Ist die MetaTrader-5-App installiert?"
    yellow "Download: https://www.metatrader5.com/de/download  (macOS-Version) -> in 'Programme' ziehen,"
    yellow "einmal starten, dann dieses Skript erneut ausführen."
    exit 1
fi
green "OK: Wine = $WINE"

if [ -z "${WINEPREFIX:-}" ]; then
    for cand in \
        "$HOME/Library/Application Support/net.metaquotes.wine.metatrader5" \
        "$HOME/.wine"; do
        if [ -d "$cand/drive_c" ]; then WINEPREFIX="$cand"; break; fi
    done
fi
if [ -z "${WINEPREFIX:-}" ]; then
    red "Wine-Prefix der MT5-App nicht gefunden."
    yellow "MetaTrader 5 einmal starten (damit der Prefix angelegt wird) und das Skript erneut ausführen."
    exit 1
fi
export WINEPREFIX
export WINEDEBUG=-all
green "OK: Prefix = $WINEPREFIX"

TERMINAL_EXE="$(find "$WINEPREFIX/drive_c" -maxdepth 4 -iname terminal64.exe 2>/dev/null | head -n 1 || true)"
if [ -n "$TERMINAL_EXE" ]; then
    green "OK: Terminal = $TERMINAL_EXE"
else
    yellow "terminal64.exe nicht gefunden - die Brücke verbindet sich mit dem laufenden Terminal."
fi

# -----------------------------------------------------------------------------
find_wine_python() {
    find "$WINEPREFIX/drive_c" -maxdepth 9 -ipath "*Python3*" -iname python.exe 2>/dev/null \
        | grep -iv -e venv -e "Lib/" | head -n 1 || true
}

step "4/5  Windows-Python im MT5-Prefix"
WINE_PY="$(find_wine_python)"
if [ -z "$WINE_PY" ]; then
    mkdir -p .cache
    if [ ! -f ".cache/$PY_INSTALLER" ]; then
        yellow "Lade $PY_INSTALLER herunter ..."
        curl -fL --progress-bar -o ".cache/$PY_INSTALLER" "$PY_URL"
    fi
    yellow "Installiere Windows-Python $PY_VERSION in den MT5-Prefix (dauert 1-3 Minuten) ..."
    "$WINE" ".cache/$PY_INSTALLER" /quiet InstallAllUsers=0 PrependPath=1 Include_test=0 \
        Include_doc=0 Include_tcltk=0 Include_launcher=0 Shortcuts=0 || true
    WINE_PY="$(find_wine_python)"
fi
if [ -z "$WINE_PY" ]; then
    red "Windows-Python konnte nicht automatisch installiert werden."
    yellow "Starte den Installer jetzt mit Oberfläche - bitte 'Add python.exe to PATH' anhaken"
    yellow "und auf 'Install Now' klicken:"
    "$WINE" ".cache/$PY_INSTALLER" || true
    WINE_PY="$(find_wine_python)"
    if [ -z "$WINE_PY" ]; then
        red "Immer noch kein python.exe im Prefix gefunden - Abbruch."
        exit 1
    fi
fi
green "OK: Windows-Python = $WINE_PY"

step "5/5  MetaTrader5-Paket im Windows-Python installieren"
"$WINE" "$WINE_PY" -m pip install --quiet --upgrade pip || true
"$WINE" "$WINE_PY" -m pip install --quiet MetaTrader5
"$WINE" "$WINE_PY" -c "import MetaTrader5 as m; print('MetaTrader5', m.__version__)"
green "OK: MetaTrader5-Paket installiert"

cat > .mt5_paths <<EOF
# Automatisch erzeugt von setup_mac.sh - wird von start.sh gelesen
WINE="$WINE"
WINEPREFIX="$WINEPREFIX"
WINE_PY="$WINE_PY"
TERMINAL_EXE="$TERMINAL_EXE"
EOF

echo
green "================================================================"
green " Einrichtung abgeschlossen!"
green " Jetzt MetaTrader 5 öffnen, 'Algo Trading' einschalten und starten mit:"
green "     bash start.sh"
green "================================================================"
