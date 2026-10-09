#!/usr/bin/env bash
# =============================================================================
#  setup_mac.sh - Einmalige, automatische Einrichtung auf macOS
#
#    bash setup_mac.sh
#
#  1. Python-Umgebung (.venv) + Pakete für den Bot
#  2. Wine + Prefix der MetaTrader-5-App finden
#  3. Windows-Python 3.11 (64-Bit, embeddable) in den MT5-Prefix entpacken
#  4. MetaTrader5-Paket im Windows-Python installieren
#  5. Gefundene Pfade in .mt5_paths speichern (für start.sh)
#
#  Überschreibbar per Umgebungsvariable: WINE=..., WINEPREFIX=...
# =============================================================================
set -euo pipefail

cd "$(dirname "$0")"
PROJECT_DIR="$(pwd)"
PY_VERSION="3.11.9"
# Embeddable-Paket (reines 64-Bit, kein Installer): Das Wine der MT5-App ist
# 64-Bit-only, der normale Python-Installer ist aber ein 32-Bit-Programm.
PY_ZIP="python-${PY_VERSION}-embed-amd64.zip"
PY_URL="https://www.python.org/ftp/python/${PY_VERSION}/${PY_ZIP}"
GET_PIP_URL="https://bootstrap.pypa.io/get-pip.py"

green() { printf "\033[1;32m%s\033[0m\n" "$*"; }
yellow() { printf "\033[1;33m%s\033[0m\n" "$*"; }
red() { printf "\033[1;31m%s\033[0m\n" "$*"; }
step() { printf "\n\033[1;36m==> %s\033[0m\n" "$*"; }

# Update-Ordner in Downloads/Schreibtisch/Dokumente, während der Bot schon in ~/GoldScalper
# eingerichtet ist? Dann keine zweite Installation anlegen - install_app.sh spielt das Update ein.
GS_HOME="${GOLD_SCALPER_HOME:-$HOME/GoldScalper}"
shopt -s nocasematch
case "$(pwd -P)" in
    "$HOME/Downloads/"?*|"$HOME/Desktop/"?*|"$HOME/Documents/"?*|"$HOME/Library/Mobile Documents/"*/?*)
        if [ -f "$GS_HOME/app_server.py" ] && [ -f "$GS_HOME/install_app.sh" ] && [ -f install_app.sh ]; then
            shopt -u nocasematch
            yellow "Der Bot ist bereits in $GS_HOME eingerichtet - spiele dieses Update dort ein ..."
            exec bash install_app.sh
        fi
        ;;
esac
shopt -u nocasematch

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
step "4/5  Windows-Python (64-Bit) im MT5-Prefix"
PY_DIR="$WINEPREFIX/drive_c/Python311"
WINE_PY="$PY_DIR/python.exe"
mkdir -p .cache
if [ ! -f "$WINE_PY" ]; then
    if [ ! -f ".cache/$PY_ZIP" ]; then
        yellow "Lade $PY_ZIP herunter ..."
        curl -fL --progress-bar -o ".cache/$PY_ZIP" "$PY_URL"
    fi
    yellow "Entpacke Python nach C:\\Python311 ..."
    mkdir -p "$PY_DIR"
    unzip -q -o ".cache/$PY_ZIP" -d "$PY_DIR"
fi
# 'import site' aktivieren, damit pip und installierte Pakete gefunden werden
for pth in "$PY_DIR"/python*._pth; do
    if [ -f "$pth" ]; then
        sed -i.bak 's/^#[[:space:]]*import site/import site/' "$pth"
        rm -f "$pth.bak"
    fi
done
if ! "$WINE" "$WINE_PY" -c "import sys; print('Windows-Python', sys.version.split()[0], sys.platform)"; then
    red "Windows-Python startet im MT5-Wine nicht - Ausgabe siehe oben."
    exit 1
fi
green "OK: Windows-Python = $WINE_PY"

step "5/5  pip + MetaTrader5-Paket im Windows-Python installieren"
if ! "$WINE" "$WINE_PY" -m pip --version >/dev/null 2>&1; then
    yellow "Installiere pip ..."
    curl -fsSL -o ".cache/get-pip.py" "$GET_PIP_URL"
    "$WINE" "$WINE_PY" ".cache/get-pip.py" --no-warn-script-location --quiet
fi
"$WINE" "$WINE_PY" -m pip install --quiet --no-warn-script-location MetaTrader5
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

# -----------------------------------------------------------------------------
# Desktop-App (Doppelklick statt Terminal) anlegen. Ein Fehler hier ändert
# nichts an der erfolgreichen Einrichtung oben.
if [ -f "$PROJECT_DIR/install_app.sh" ]; then
    echo
    if ! bash "$PROJECT_DIR/install_app.sh"; then
        echo
        yellow "Hinweis: Die Desktop-App konnte nicht angelegt werden (Ausgabe siehe oben)."
        yellow "Die Einrichtung des Bots ist trotzdem abgeschlossen (Start mit: bash start.sh)."
        yellow "Desktop-App später erneut versuchen mit:   bash install_app.sh"
    fi
fi
exit 0
