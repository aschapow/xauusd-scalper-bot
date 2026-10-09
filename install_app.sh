#!/usr/bin/env bash
# =============================================================================
#  install_app.sh - Legt die Desktop-App "Gold Scalper" an (einmalig, macOS)
#
#    bash install_app.sh              # App bauen + Alias auf den Schreibtisch
#    bash install_app.sh --entfernen  # App, Schreibtisch-Alias und Autostart entfernen
#    bash install_app.sh --hierlassen # Projektordner NICHT aus Downloads/Schreibtisch/Dokumente umziehen
#
#  Liegt der Projektordner in Downloads, Schreibtisch, Dokumente oder iCloud Drive, zieht
#  er automatisch nach ~/GoldScalper um (macOS sperrt Apps den Zugriff auf diese Ordner).
#
#  Danach genügt ein Doppelklick auf "Gold Scalper" (Schreibtisch, Launchpad,
#  Spotlight oder Ordner "Programme" im Benutzerordner): Der Bot-Server startet
#  unsichtbar im Hintergrund und das Retro-Trading-Fenster öffnet sich.
#
#  Erzeugt:
#    ~/Applications/Gold Scalper.app   (App mit Pixel-Art-Symbol)
#    ~/Desktop/Gold Scalper            (Alias auf dem Schreibtisch)
#
#  Der Pfad zu DIESEM Projektordner wird fest in die App geschrieben.
#  Ordner verschoben/umbenannt? Dann dieses Skript einfach erneut ausführen.
# =============================================================================
set -euo pipefail

cd "$(dirname "$0")"
PROJECT_DIR="$(pwd -P)"

APP_NAME="Gold Scalper"
APP_ID="com.goldscalper.app"
APP_VERSION="1.0"
APP_EXEC="GoldScalper"
DEFAULT_PORT="8765"

if [ -z "${HOME:-}" ] || [ "$HOME" = "/" ]; then
    echo "HOME ist nicht gesetzt - Abbruch." >&2
    exit 1
fi
APPS_DIR="$HOME/Applications"
APP_DIR="$APPS_DIR/$APP_NAME.app"
DESKTOP_DIR="$HOME/Desktop"
LAUNCH_AGENT="$HOME/Library/LaunchAgents/$APP_ID.plist"
PY="$PROJECT_DIR/.venv/bin/python"

green() { printf "\033[1;32m%s\033[0m\n" "$*"; }
yellow() { printf "\033[1;33m%s\033[0m\n" "$*"; }
red() { printf "\033[1;31m%s\033[0m\n" "$*"; }
step() { printf "\n\033[1;36m==> %s\033[0m\n" "$*"; }
have() { command -v "$1" >/dev/null 2>&1; }

IS_MAC=0
if [ "$(uname -s 2>/dev/null || true)" = "Darwin" ]; then IS_MAC=1; fi

TMP_DIR=""
BUILD_DIR=""
cleanup() {
    if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then rm -rf "$TMP_DIR"; fi
    if [ -n "$BUILD_DIR" ] && [ -d "$BUILD_DIR" ]; then rm -rf "$BUILD_DIR"; fi
}
trap cleanup EXIT

# Ist an diesem Pfad unser Schreibtisch-Symbol (Symlink auf die App oder Finder-Alias)?
# Echte Ordner und normale Dateien werden nie angefasst.
is_our_alias() {
    local path="$1" size hex flags
    if [ -L "$path" ]; then
        case "$(readlink "$path" 2>/dev/null)" in
            *"/$APP_NAME.app"|*"/$APP_NAME.app/") return 0 ;;
        esac
        return 1
    fi
    [ -f "$path" ] || return 1
    if [ "$IS_MAC" -eq 1 ] && have xattr; then
        # Finder-Info: Byte 9 enthält das Alias-Flag (0x80)
        hex="$(xattr -px com.apple.FinderInfo "$path" 2>/dev/null | tr -d ' \n' || true)"
        [ "${#hex}" -ge 18 ] || return 1          # keine Finder-Info -> kein Alias
        flags="${hex:16:2}"
        case "$flags" in
            [0-9A-Fa-f][0-9A-Fa-f]) [ $((16#$flags & 128)) -ne 0 ] && return 0 ;;
        esac
        return 1
    fi
    # ohne Finder-Info (kein Mac): nur kleine Dateien gelten als Alias
    size="$(wc -c < "$path" 2>/dev/null | tr -d '[:space:]')"
    [ -n "$size" ] && [ "$size" -lt 2000000 ]
}

# Laufende App (Server) beenden - der Bot hält an, offene Positionen bleiben per SL/TP geschützt
stop_running_server() {
    local server_pids="" stop_port="${GOLD_SCALPER_PORT:-$DEFAULT_PORT}"
    if have curl && have lsof \
            && curl --noproxy '*' -sS -m 3 "http://127.0.0.1:$stop_port/api/health" 2>/dev/null | grep -q 'gold-scalper'; then
        server_pids="$(lsof -nP -t -iTCP:"$stop_port" -sTCP:LISTEN 2>/dev/null || true)"
    fi
    if [ -n "$server_pids" ]; then
        yellow "Laufende App wird beendet ..."
        # shellcheck disable=SC2086
        kill $server_pids 2>/dev/null || true
        sleep 3
    elif have pkill && pkill -f "$PROJECT_DIR/app_server.py" 2>/dev/null; then
        yellow "Laufende App wird beendet ..."
        sleep 3
    fi
}

# Name des von macOS geschützten Ordners, in dem $1 liegt (sonst Rückgabe 1)
protected_folder() {
    case "$1/" in
        "$HOME/Downloads/"*) echo "Downloads" ;;
        "$HOME/Desktop/"*) echo "Schreibtisch" ;;
        "$HOME/Documents/"*) echo "Dokumente" ;;
        "$HOME/Library/Mobile Documents/"*) echo "iCloud Drive" ;;
        *) return 1 ;;
    esac
}

# =============================================================================
#  Deinstallation
# =============================================================================
if [ "${1:-}" = "--entfernen" ] || [ "${1:-}" = "--uninstall" ] || [ "${1:-}" = "--remove" ]; then
    step "Gold Scalper entfernen"
    stop_running_server
    if [ -d "$APP_DIR" ]; then
        rm -rf "$APP_DIR"
        green "OK: $APP_DIR entfernt"
    else
        yellow "App war nicht installiert: $APP_DIR"
    fi
    for name in "$APP_NAME" "$APP_NAME (App)"; do
        if [ -e "$DESKTOP_DIR/$name" ] || [ -L "$DESKTOP_DIR/$name" ]; then
            if is_our_alias "$DESKTOP_DIR/$name"; then
                rm -f "$DESKTOP_DIR/$name"
                green "OK: Schreibtisch-Alias '$name' entfernt"
            fi
        fi
    done
    if [ -f "$LAUNCH_AGENT" ]; then
        if [ "$IS_MAC" -eq 1 ] && have launchctl; then
            launchctl unload "$LAUNCH_AGENT" >/dev/null 2>&1 || true
        fi
        rm -f "$LAUNCH_AGENT"
        green "OK: Autostart beim Anmelden entfernt"
    fi
    if [ "$IS_MAC" -eq 1 ] && have pmset && pmset -g 2>/dev/null | grep -Eq '^[[:space:]]*SleepDisabled[[:space:]]+1'; then
        yellow "Achtung: Der Deckel-Modus (Ruhezustand aus) ist noch AKTIV."
        yellow "Ausschalten mit:   sudo pmset -a disablesleep 0"
    fi
    green "Fertig. Der Projektordner selbst (Bot, Einstellungen, Logs) bleibt erhalten."
    exit 0
fi

if [ "$IS_MAC" -ne 1 ]; then
    yellow "Hinweis: Dies ist kein Mac - die App wird trotzdem gebaut (nur zum Testen)."
fi

# =============================================================================
#  Umzug aus Downloads / Schreibtisch / Dokumente / iCloud
# =============================================================================
# macOS sperrt per Doppelklick gestarteten Apps den Zugriff auf diese Ordner
# ("Operation not permitted"). Das Terminal darf es - die App nicht. Deshalb zieht
# der Bot einmalig in einen eigenen Ordner im Benutzerordner um (Standard: ~/GoldScalper).
KEEP_LOCATION=0
for arg in ${@+"$@"}; do
    case "$arg" in
        --hierlassen|--keep-location) KEEP_LOCATION=1 ;;
    esac
done
if folder_name="$(protected_folder "$PROJECT_DIR")" && [ "$KEEP_LOCATION" -eq 0 ]; then
    TARGET_DIR="${GOLD_SCALPER_HOME:-$HOME/GoldScalper}"
    OLD_DIR="$PROJECT_DIR"
    step "Umzug: Bot-Ordner aus '$folder_name' nach $TARGET_DIR"
    echo "macOS erlaubt einer per Doppelklick gestarteten App keinen Zugriff auf den Ordner"
    echo "'$folder_name'. Der Bot zieht deshalb einmalig um - mit allem Drum und Dran"
    echo "(Python-Umgebung, MT5-Brücke, Zugangsdaten, Einstellungen, Logs)."
    if protected_folder "$TARGET_DIR" >/dev/null; then
        red "Zielordner $TARGET_DIR liegt selbst in einem geschützten Ordner - bitte GOLD_SCALPER_HOME anders setzen."
        exit 1
    fi
    if [ -e "$TARGET_DIR" ] || [ -L "$TARGET_DIR" ]; then
        if [ -d "$TARGET_DIR" ] && [ ! -L "$TARGET_DIR" ] && [ -z "$(ls -A "$TARGET_DIR" 2>/dev/null)" ]; then
            rmdir "$TARGET_DIR"
        else
            red "Der Ordner $TARGET_DIR existiert bereits und ist nicht leer."
            red "Bitte ihn umbenennen (oder den Inhalt prüfen) und dieses Skript erneut starten."
            exit 1
        fi
    fi
    yellow "Falls der Bot noch im Terminal läuft (bash start.sh / bot): dort vorher Strg+C drücken."
    stop_running_server
    if ! mv "$OLD_DIR" "$TARGET_DIR"; then
        red "Umzug fehlgeschlagen - es wurde nichts verändert. Bitte erneut versuchen."
        exit 1
    fi
    cd "$TARGET_DIR"
    PROJECT_DIR="$(pwd -P)"
    PY="$PROJECT_DIR/.venv/bin/python"
    green "OK: Bot liegt jetzt in $PROJECT_DIR"
    # Terminal-Kurzbefehl (z. B. alias bot='bash ~/Downloads/xauusd-scalper-bot/start.sh') umstellen
    for rc in "$HOME/.zshrc" "$HOME/.bash_profile" "$HOME/.bashrc"; do
        [ -f "$rc" ] || continue
        if [ -x "$PY" ] && "$PY" - "$rc" "$OLD_DIR" "$PROJECT_DIR" "$HOME" <<'RC_EOF'
import sys
rc, old, new, home = sys.argv[1:5]
old_tilde = "~" + old[len(home):] if old.startswith(home + "/") else None
with open(rc, encoding="utf-8", errors="surrogateescape") as f:
    lines = f.readlines()
changed = False
for i, line in enumerate(lines):
    if not line.lstrip().startswith("alias "):
        continue
    new_line = line.replace(old + "/", new + "/")
    if old_tilde:
        new_line = new_line.replace(old_tilde + "/", new + "/")
    if new_line != line:
        lines[i] = new_line
        changed = True
if not changed:
    sys.exit(1)
with open(rc + ".goldscalper.bak", "w", encoding="utf-8", errors="surrogateescape") as f:
    with open(rc, encoding="utf-8", errors="surrogateescape") as orig:
        f.write(orig.read())
with open(rc, "w", encoding="utf-8", errors="surrogateescape") as f:
    f.writelines(lines)
RC_EOF
        then
            green "OK: Terminal-Kurzbefehl in $(basename "$rc") auf den neuen Ordner umgestellt"
        fi
    done
fi

# =============================================================================
step "1/5  Python-Umgebung prüfen"
if [ ! -x "$PY" ]; then
    red "Die Python-Umgebung (.venv) fehlt - bitte zuerst einmal ausführen:"
    red "     bash setup_mac.sh"
    exit 1
fi
if [ ! -f "$PROJECT_DIR/app_server.py" ] || [ ! -f "$PROJECT_DIR/macos.py" ]; then
    red "app_server.py / macos.py fehlen im Projektordner - ist das Update vollständig entpackt?"
    exit 1
fi
if ! "$PY" -m pip install -q -r requirements.txt; then
    if "$PY" -c "import aiohttp, rich, dotenv" >/dev/null 2>&1; then
        yellow "Warnung: pip konnte nicht aktualisieren (kein Internet?) - vorhandene Pakete werden verwendet."
    else
        red "Pakete konnten nicht installiert werden (Internetverbindung?). Bitte erneut versuchen."
        exit 1
    fi
fi
if ! "$PY" -c "import aiohttp, rich, dotenv" >/dev/null 2>&1; then
    red "Das Paket 'aiohttp' fehlt in .venv - bitte 'bash setup_mac.sh' erneut ausführen."
    exit 1
fi
green "OK: $("$PY" --version 2>&1) mit aiohttp"

# =============================================================================
step "2/5  App bauen: $APP_DIR"
mkdir -p "$APPS_DIR"
TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/goldscalper.XXXXXX")"
BUILD_DIR="$APPS_DIR/.$APP_NAME.app.build.$$"
rm -rf "$BUILD_DIR"
mkdir -p "$BUILD_DIR/Contents/MacOS" "$BUILD_DIR/Contents/Resources"

cat > "$BUILD_DIR/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleDevelopmentRegion</key>
	<string>de</string>
	<key>CFBundleName</key>
	<string>$APP_NAME</string>
	<key>CFBundleDisplayName</key>
	<string>$APP_NAME</string>
	<key>CFBundleIdentifier</key>
	<string>$APP_ID</string>
	<key>CFBundleExecutable</key>
	<string>$APP_EXEC</string>
	<key>CFBundleIconFile</key>
	<string>AppIcon</string>
	<key>CFBundlePackageType</key>
	<string>APPL</string>
	<key>CFBundleSignature</key>
	<string>????</string>
	<key>CFBundleInfoDictionaryVersion</key>
	<string>6.0</string>
	<key>CFBundleShortVersionString</key>
	<string>$APP_VERSION</string>
	<key>CFBundleVersion</key>
	<string>$APP_VERSION</string>
	<key>LSMinimumSystemVersion</key>
	<string>10.13</string>
	<key>LSApplicationCategoryType</key>
	<string>public.app-category.finance</string>
	<key>NSHighResolutionCapable</key>
	<true/>
	<key>NSHumanReadableCopyright</key>
	<string>Gold Scalper - XAU/USD Scalping-Bot (Demo)</string>
</dict>
</plist>
EOF
printf 'APPL????' > "$BUILD_DIR/Contents/PkgInfo"
if have plutil && [ "$IS_MAC" -eq 1 ]; then
    plutil -lint "$BUILD_DIR/Contents/Info.plist" >/dev/null
fi

# --- Starter-Skript (Contents/MacOS/GoldScalper) ---------------------------------
LAUNCHER="$BUILD_DIR/Contents/MacOS/$APP_EXEC"
{
    echo '#!/bin/bash'
    echo '# Gold Scalper - Starter der Desktop-App (erzeugt von install_app.sh).'
    echo '# Nicht von Hand ändern: Projektordner verschoben? -> bash install_app.sh erneut ausführen.'
    printf 'PROJECT_DIR=%q\n' "$PROJECT_DIR"
    printf 'DEFAULT_PORT=%q\n' "$DEFAULT_PORT"
} > "$LAUNCHER"
cat >> "$LAUNCHER" <<'LAUNCHER_EOF'

set -u
# --hintergrund: Autostart beim Anmelden (LaunchAgent startet die App über "open") -> kein Fenster
BACKGROUND=0
for arg in ${@+"$@"}; do
    case "$arg" in
        --hintergrund|--background) BACKGROUND=1 ;;
    esac
done
PORT="${GOLD_SCALPER_PORT:-$DEFAULT_PORT}"
URL="http://127.0.0.1:$PORT/"
PY="$PROJECT_DIR/.venv/bin/python"
SERVER="$PROJECT_DIR/app_server.py"
NL='
'
# Aus dem Finder gestartet gibt es nur einen minimalen PATH/keine Sprache.
export PATH="${PATH:+$PATH:}/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8
export COLUMNS="${COLUMNS:-160}"                 # breitere Zeilen im app.log
if [ -z "${LANG:-}" ] && [ -z "${LC_ALL:-}" ]; then export LANG="en_US.UTF-8"; fi

LOG_DIR="$PROJECT_DIR/logs"
LOG="$LOG_DIR/app.log"
# Nie den Projektordner selbst anlegen (kein mkdir -p): fehlt er, kommt das Log nach ~/Library/Logs
if ! { [ -d "$PROJECT_DIR" ] && { [ -d "$LOG_DIR" ] || mkdir "$LOG_DIR"; } && touch "$LOG"; } 2>/dev/null; then
    LOG_DIR="$HOME/Library/Logs/Gold Scalper"
    LOG="$LOG_DIR/app.log"
    mkdir -p "$LOG_DIR" 2>/dev/null
    touch "$LOG" 2>/dev/null
fi

note() {
    printf '%s [Starter] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$LOG" 2>/dev/null || true
}

# Meldung als macOS-Dialog (Text wird als Argument übergeben -> kein Escaping nötig)
dialog() {
    local text="$1" logfile="${2:-}" answer=""
    note "Meldung: $text"
    if [ "$(uname -s 2>/dev/null)" != "Darwin" ] || ! command -v osascript >/dev/null 2>&1; then
        printf 'Gold Scalper: %s\n' "$text" >&2
        return 0
    fi
    if [ -n "$logfile" ] && [ -f "$logfile" ]; then
        answer="$(osascript -e 'on run argv' -e 'activate' \
            -e 'set r to display dialog (item 1 of argv) with title "Gold Scalper" buttons {"Log anzeigen", "OK"} default button "OK" with icon caution' \
            -e 'return button returned of r' -e 'end run' "$text" 2>/dev/null)"
        if [ "$answer" = "Log anzeigen" ]; then
            open -e "$logfile" >/dev/null 2>&1 || open "$logfile" >/dev/null 2>&1
        fi
    else
        osascript -e 'on run argv' -e 'activate' \
            -e 'display dialog (item 1 of argv) with title "Gold Scalper" buttons {"OK"} default button "OK" with icon caution' \
            -e 'end run' "$text" >/dev/null 2>&1
    fi
    return 0
}

port_open() {
    if command -v nc >/dev/null 2>&1; then
        nc -z 127.0.0.1 "$PORT" >/dev/null 2>&1
        return $?
    fi
    (exec 3<>"/dev/tcp/127.0.0.1/$PORT") >/dev/null 2>&1
}

# 0 = dort läuft Gold Scalper, 1 = ein anderes Programm belegt den Port
is_gold_scalper() {
    local body rc
    command -v curl >/dev/null 2>&1 || return 0
    body="$(curl --noproxy '*' -sS -m 3 "${URL}api/health" 2>/dev/null)"
    rc=$?
    if [ "$rc" -eq 28 ]; then return 0; fi          # Zeitüberschreitung: Server beschäftigt
    case "$body" in
        *gold-scalper*) return 0 ;;
    esac
    return 1
}

# 0 = der Server dort wird gerade beendet ("App beenden" läuft noch)
server_stopping() {
    command -v curl >/dev/null 2>&1 || return 1
    case "$(curl --noproxy '*' -sS -m 3 "${URL}api/health" 2>/dev/null)" in
        *'"stopping":true'*) return 0 ;;
    esac
    return 1
}

open_window() {
    if "$PY" -c 'import sys; sys.path.insert(0, sys.argv[1]); import macos; sys.exit(0 if macos.open_app_window(sys.argv[2]) else 1)' \
            "$PROJECT_DIR" "$URL" >> "$LOG" 2>&1; then
        return 0
    fi
    if open "$URL" >/dev/null 2>&1; then
        return 0
    fi
    dialog "Bitte im Browser diese Adresse öffnen:${NL}${NL}$URL"
}

# --- Prüfungen -----------------------------------------------------------------
if [ ! -d "$PROJECT_DIR" ]; then
    dialog "Der Projektordner wurde nicht gefunden:${NL}${NL}$PROJECT_DIR${NL}${NL}Wurde er verschoben oder umbenannt? Dann im neuen Ordner einmal im Terminal ausführen:${NL}bash install_app.sh"
    exit 1
fi
if [ ! -x "$PY" ] || [ ! -f "$SERVER" ]; then
    dialog "Gold Scalper ist noch nicht vollständig eingerichtet (Python-Umgebung oder app_server.py fehlt).${NL}${NL}Bitte im Projektordner einmal im Terminal ausführen:${NL}bash setup_mac.sh"
    exit 1
fi
cd "$PROJECT_DIR" || exit 1

# --- Server starten (falls er nicht schon läuft) --------------------------------------
# Direkt nach "App beenden" (F12) erneut geöffnet? Erst warten, bis der alte Server weg ist,
# sonst hinge das neue Fenster an einem Server, der sich gleich beendet.
if port_open && server_stopping; then
    note "Server wird gerade beendet - warte und starte dann neu"
    waited=0
    while [ "$waited" -lt 150 ] && port_open; do      # max. 75 s
        sleep 0.5
        waited=$((waited + 1))
    done
fi
if port_open; then
    if ! is_gold_scalper; then
        dialog "Port $PORT wird von einem anderen Programm belegt. Bitte dieses Programm beenden und Gold Scalper erneut öffnen."
        exit 1
    fi
    note "Server läuft bereits - öffne Fenster"
else
    # Log klein halten (> 5 MB -> app.log.1)
    size="$(wc -c < "$LOG" 2>/dev/null | tr -d '[:space:]')"
    if [ -n "$size" ] && [ "$size" -gt 5000000 ]; then
        mv -f "$LOG" "$LOG.1" 2>/dev/null
        touch "$LOG" 2>/dev/null
    fi
    start_lines="$(wc -l < "$LOG" 2>/dev/null | tr -d '[:space:]')"
    start_lines="${start_lines:-0}"
    printf '\n===== %s  Gold Scalper startet (Port %s) =====\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$PORT" >> "$LOG" 2>/dev/null

    # Eigene Sitzung (setsid): Der Server läuft weiter, wenn dieser Starter endet. Bewusst OHNE
    # nohup: Das macOS-nohup löst den Prozess von der Anmelde-Sitzung (Aqua) - dann fehlen ggf.
    # Passwortdialog (Deckel-Modus), Mitteilungen und das Öffnen von MetaTrader 5.
    # SIGHUP ignoriert der Server selbst (app_server.py), Ein-/Ausgabe ist umgeleitet.
    trap '' HUP
    "$PY" -c 'import os, sys
try:
    os.setsid()
except OSError:
    pass
os.execv(sys.argv[1], sys.argv[1:])' "$PY" "$SERVER" --no-browser --port "$PORT" >> "$LOG" 2>&1 < /dev/null &
    server_pid=$!

    ready=0
    tries=0
    while [ "$tries" -lt 50 ]; do                  # 50 x 0,5 s = 25 s
        if port_open; then ready=1; break; fi
        if ! kill -0 "$server_pid" 2>/dev/null; then
            sleep 0.5
            if port_open; then ready=1; fi       # z. B. parallel gestartete Instanz
            break
        fi
        sleep 0.5
        tries=$((tries + 1))
    done

    if [ "$ready" -ne 1 ]; then
        # nur die Ausgabe dieses Startversuchs (ohne Leerzeile + Kopfzeile)
        tail_text="$(tail -n +"$((start_lines + 3))" "$LOG" 2>/dev/null | tail -n 12 | cut -c 1-180)"
        if kill -0 "$server_pid" 2>/dev/null; then
            reason="Der Server antwortet nach 25 Sekunden noch nicht und wurde beendet."
            kill "$server_pid" 2>/dev/null
            sleep 3
            kill -9 "$server_pid" 2>/dev/null
        else
            reason="Der Server wurde unerwartet beendet."
        fi
        case "$tail_text" in
            *"Operation not permitted"*)
                case "$PROJECT_DIR/" in
                    "$HOME/Downloads/"*|"$HOME/Desktop/"*|"$HOME/Documents/"*|"$HOME/Library/Mobile Documents/"*)
                        dialog "macOS erlaubt Gold Scalper keinen Zugriff auf den Ordner, in dem der Bot liegt:${NL}${NL}${PROJECT_DIR}${NL}${NL}(Downloads, Schreibtisch und Dokumente sind für Apps gesperrt.)${NL}${NL}Lösung - einmal im Terminal eingeben:${NL}${NL}bash \"${PROJECT_DIR}/install_app.sh\"${NL}${NL}Der Bot zieht dann nach ~/GoldScalper um und die App startet danach normal." "$LOG"
                        ;;
                    *)
                        dialog "macOS verweigert Gold Scalper den Zugriff auf:${NL}${NL}${PROJECT_DIR}${NL}${NL}Bitte in den Systemeinstellungen unter 'Datenschutz & Sicherheit' > 'Dateien und Ordner' bzw. 'Festplattenvollzugriff' Gold Scalper erlauben - oder den Ordner nach ~/GoldScalper verschieben und dort einmal 'bash install_app.sh' ausführen." "$LOG"
                        ;;
                esac
                ;;
            *)
                dialog "Gold Scalper konnte nicht gestartet werden.${NL}${reason}${NL}${NL}Letzte Zeilen aus ${LOG}:${NL}${NL}${tail_text:-(keine Ausgabe)}" "$LOG"
                ;;
        esac
        exit 1
    fi
    note "Server gestartet (PID $server_pid)"
fi

if [ "$BACKGROUND" -eq 1 ]; then
    note "Autostart: Server läuft im Hintergrund (Fenster per Doppelklick auf Gold Scalper)"
    exit 0
fi
open_window
exit 0
LAUNCHER_EOF
chmod 755 "$LAUNCHER"
bash -n "$LAUNCHER"

# --- Symbol (Contents/Resources/AppIcon.icns) ------------------------------------------
ICNS="$BUILD_DIR/Contents/Resources/AppIcon.icns"
ICONSET="$TMP_DIR/AppIcon.iconset"
icon_ok=0
if have iconutil; then
    if ! "$PY" make_icon.py --iconset "$ICONSET" >/dev/null 2>&1; then
        # Ersatzweg: ein großes Bild zeichnen und mit sips verkleinern
        rm -rf "$ICONSET"
        mkdir -p "$ICONSET"
        if have sips && "$PY" make_icon.py "$TMP_DIR/AppIcon-1024.png" 1024 >/dev/null 2>&1; then
            for spec in 16:icon_16x16 32:icon_16x16@2x 32:icon_32x32 64:icon_32x32@2x \
                        128:icon_128x128 256:icon_128x128@2x 256:icon_256x256 512:icon_256x256@2x \
                        512:icon_512x512 1024:icon_512x512@2x; do
                px="${spec%%:*}"
                name="${spec#*:}"
                sips -z "$px" "$px" "$TMP_DIR/AppIcon-1024.png" --out "$ICONSET/$name.png" >/dev/null 2>&1 || true
            done
        fi
    fi
    if [ -f "$ICONSET/icon_512x512@2x.png" ] && iconutil -c icns "$ICONSET" -o "$ICNS" >/dev/null 2>&1 && [ -s "$ICNS" ]; then
        icon_ok=1
    fi
fi
if [ "$icon_ok" -ne 1 ]; then
    # ohne iconutil: .icns direkt in Python schreiben
    rm -f "$ICNS"
    if "$PY" make_icon.py --icns "$ICNS" >/dev/null 2>&1 && [ -s "$ICNS" ]; then
        icon_ok=1
    fi
fi
if [ "$icon_ok" -eq 1 ]; then
    green "OK: Symbol erstellt"
else
    rm -f "$ICNS"
    yellow "Symbol konnte nicht erstellt werden - die App funktioniert trotzdem (Standard-Symbol)."
fi

# --- alte Version ersetzen -------------------------------------------------------------
rm -rf "$APP_DIR"
mv "$BUILD_DIR" "$APP_DIR"
BUILD_DIR=""
green "OK: App gebaut"

# =============================================================================
step "3/5  macOS-Freigabe"
if have xattr; then
    xattr -dr com.apple.quarantine "$APP_DIR" >/dev/null 2>&1 || true
fi
touch "$APP_DIR"
LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
if [ -x "$LSREGISTER" ]; then
    "$LSREGISTER" -f "$APP_DIR" >/dev/null 2>&1 || true
fi
# Autostart-Eintrag (falls aktiv) auf diesen Projektordner aktualisieren
if [ -f "$LAUNCH_AGENT" ]; then
    if "$PY" -c 'import sys; sys.path.insert(0, sys.argv[1]); import macos; ok, msg = macos.set_autostart(True, sys.argv[2], sys.argv[3]); print(msg); sys.exit(0 if ok else 1)' \
            "$PROJECT_DIR" "$PY" "$PROJECT_DIR/app_server.py" >/dev/null 2>&1; then
        green "OK: Autostart beim Anmelden auf diesen Ordner aktualisiert"
    else
        yellow "Hinweis: Autostart-Eintrag konnte nicht aktualisiert werden (in der App unter SETUP aus- und wieder einschalten)."
    fi
fi
green "OK: App freigegeben"

# =============================================================================
step "4/5  Symbol auf den Schreibtisch legen"
ALIAS_NAME="$APP_NAME"
desktop_done=0
if [ ! -d "$DESKTOP_DIR" ]; then
    yellow "Kein Schreibtisch-Ordner gefunden - Alias übersprungen."
else
    target="$DESKTOP_DIR/$ALIAS_NAME"
    if [ -e "$target" ] || [ -L "$target" ]; then
        if is_our_alias "$target"; then
            rm -f "$target"
        else
            # z. B. ein echter Ordner mit diesem Namen -> nicht anfassen
            ALIAS_NAME="$APP_NAME (App)"
            target="$DESKTOP_DIR/$ALIAS_NAME"
            if [ -e "$target" ] || [ -L "$target" ]; then
                if is_our_alias "$target"; then rm -f "$target"; fi
            fi
        fi
    fi
    if [ "$IS_MAC" -eq 1 ] && have osascript; then
        if osascript -e 'on run argv' \
                -e 'set appRef to (POSIX file (item 1 of argv)) as alias' \
                -e 'set deskRef to (POSIX file (item 2 of argv)) as alias' \
                -e 'tell application "Finder" to make new alias file at deskRef to appRef with properties {name:(item 3 of argv)}' \
                -e 'end run' "$APP_DIR" "$DESKTOP_DIR" "$ALIAS_NAME" >/dev/null 2>&1 \
                && { [ -e "$target" ] || [ -L "$target" ]; }; then
            desktop_done=1
            green "OK: Alias '$ALIAS_NAME' auf dem Schreibtisch"
        fi
    fi
    if [ "$desktop_done" -ne 1 ] && [ ! -e "$target" ] && [ ! -L "$target" ]; then
        if ln -s "$APP_DIR" "$target" 2>/dev/null; then
            desktop_done=1
            green "OK: Verknüpfung '$ALIAS_NAME' auf dem Schreibtisch"
        fi
    fi
    if [ "$desktop_done" -ne 1 ]; then
        yellow "Schreibtisch-Symbol konnte nicht angelegt werden - die App liegt in: $APP_DIR"
    fi
fi

# =============================================================================
step "5/5  Fertig"
echo
green "================================================================"
green " Die Desktop-App ist installiert!"
green ""
if [ "$desktop_done" -eq 1 ]; then
    green "   Doppelklick auf  >> $ALIAS_NAME <<  auf dem Schreibtisch"
    green "   (auch über Launchpad / Spotlight / Programme im Benutzerordner)"
else
    green "   Doppelklick auf  >> $APP_NAME <<  im Ordner ~/Applications"
    green "   (Programme im Benutzerordner, auch über Launchpad / Spotlight)"
fi
green ""
green " Das Fenster mit dem Trading-Terminal öffnet sich - Terminal wird"
green " nicht mehr gebraucht. Tipp: App aus ~/Applications ins Dock ziehen."
green " Fenster schließen = Bot läuft weiter. Ganz beenden: F12 in der App."
green "================================================================"
if [ "$IS_MAC" -eq 1 ]; then
    echo
    yellow "Der Bot liegt in: $PROJECT_DIR"
    yellow "Im Terminal ab jetzt:  cd \"$PROJECT_DIR\""
fi
