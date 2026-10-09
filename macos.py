from __future__ import annotations

# macos.py - Kleine Mac-Helfer für die Desktop-App.
#
# * Mitteilungen (Notification Center) über osascript
# * Mac wach halten (caffeinate) solange der Bot läuft
# * "Deckel-Modus": Ruhezustand auch bei zugeklapptem Deckel verhindern
#   (pmset disablesleep, braucht das Administrator-Passwort)
# * Autostart beim Anmelden (LaunchAgent)
# * App-Fenster öffnen (Chrome/Brave/Edge im App-Modus, sonst Standard-Browser)
#
# Alle Funktionen sind auf anderen Systemen saubere No-ops mit Rückmeldung,
# damit die App (und ihre Tests) auch unter Linux laufen.

import logging
import os
import plistlib
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import List, Optional, Tuple

log = logging.getLogger("macos")

LAUNCH_AGENT_LABEL = "com.goldscalper.app"
LAUNCH_AGENT_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"
# Von install_app.sh angelegte App (Starter: Contents/MacOS/GoldScalper)
APP_BUNDLE_PATH = Path.home() / "Applications" / "Gold Scalper.app"
APP_LOG_DIR = Path.home() / "Library" / "Logs" / "Gold Scalper"
# Ordner mit macOS-Datenschutz (TCC): ein LaunchAgent, der Python direkt startet, darf dort
# oft nicht lesen - die Freigabe gilt nur für die per Doppelklick gestartete App.
_PROTECTED_DIRS = ("Desktop", "Documents", "Downloads")

_BROWSERS = (
    "Google Chrome.app",
    "Brave Browser.app",
    "Microsoft Edge.app",
    "Chromium.app",
)


def is_macos() -> bool:
    return sys.platform == "darwin"


def _reap(proc: subprocess.Popen) -> None:
    """Kindprozess im Hintergrund einsammeln (keine Zombies, blockiert nie)."""
    threading.Thread(target=proc.wait, name="reap", daemon=True).start()


def _applescript_string(text: object, limit: int = 300) -> str:
    """Sicheres AppleScript-String-Literal (Backslashes/Anführungszeichen escapen,
    Steuerzeichen entfernen)."""
    raw = str(text if text is not None else "")
    raw = raw.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    raw = "".join(ch for ch in raw if ch >= " " and ch != "\x7f")[:limit]
    return '"' + raw.replace("\\", "\\\\").replace('"', '\\"') + '"'


# =============================================================================
#  Mitteilungen
# =============================================================================
def notify(title: str, message: str, subtitle: Optional[str] = None) -> bool:
    """macOS-Mitteilung anzeigen (nicht blockierend). Rückgabe: ob gesendet."""
    if not is_macos():
        log.debug("Mitteilung (nur macOS): %s - %s", title, message)
        return False
    script = f"display notification {_applescript_string(message)} with title {_applescript_string(title, 80)}"
    if subtitle:
        script += f" subtitle {_applescript_string(subtitle, 120)}"
    try:
        proc = subprocess.Popen(["osascript", "-e", script], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    except OSError as exc:
        log.debug("Mitteilung fehlgeschlagen: %s", exc)
        return False
    _reap(proc)
    return True


# =============================================================================
#  Wach halten
# =============================================================================
class KeepAwake:
    """Startet `caffeinate -ims -w <pid>`: kein Ruhezustand (Idle/System/Platte),
    solange dieser Prozess lebt. start()/stop() sind idempotent."""

    def __init__(self) -> None:
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()

    @property
    def active(self) -> bool:
        proc = self._proc
        return proc is not None and proc.poll() is None

    def start(self) -> bool:
        with self._lock:
            if self.active:
                return True
            if not is_macos():
                return False
            exe = shutil.which("caffeinate") or "/usr/bin/caffeinate"
            if not os.path.exists(exe):
                log.warning("caffeinate nicht gefunden - Mac kann einschlafen")
                return False
            try:
                self._proc = subprocess.Popen([exe, "-ims", "-w", str(os.getpid())], stdin=subprocess.DEVNULL,
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                              close_fds=True)
            except OSError as exc:
                log.warning("caffeinate konnte nicht gestartet werden: %s", exc)
                return False
            log.info("Mac bleibt wach, solange der Bot läuft (caffeinate)")
            return True

    def stop(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
            log.info("Wachhalten beendet - Mac darf wieder einschlafen")


# =============================================================================
#  Deckel-Modus (pmset disablesleep)
# =============================================================================
def lid_mode_status() -> Optional[bool]:
    """True/False = Ruhezustand deaktiviert ja/nein, None = unbekannt (kein Mac)."""
    if not is_macos():
        return None
    try:
        out = subprocess.run(["pmset", "-g"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"^\s*SleepDisabled\s+(\d+)", out or "", re.MULTILINE)
    if match is None:
        return False
    return match.group(1) != "0"


def set_lid_mode(enabled: bool) -> Tuple[bool, str]:
    """Schaltet den Ruhezustand systemweit ab/an. Zeigt den macOS-Passwortdialog
    (blockierend - im Executor aufrufen)."""
    if not is_macos():
        return False, "Der Deckel-Modus ist nur auf dem Mac verfügbar."
    value = 1 if enabled else 0
    prompt = ("Gold Scalper möchte den Ruhezustand bei zugeklapptem Deckel ausschalten."
              if enabled else "Gold Scalper möchte den normalen Ruhezustand wiederherstellen.")
    script = (f'do shell script "/usr/bin/pmset -a disablesleep {value}" '
              f"with prompt {_applescript_string(prompt)} with administrator privileges")
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        return False, "Keine Eingabe im Passwortdialog - Deckel-Modus wurde nicht geändert."
    except OSError as exc:
        return False, f"Deckel-Modus konnte nicht geändert werden: {exc}"
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "").strip()
        if "-128" in err or "cancel" in err.lower() or "abgebrochen" in err.lower():
            return False, "Abgebrochen - Deckel-Modus wurde nicht geändert."
        return False, f"Deckel-Modus konnte nicht geändert werden: {err or 'unbekannter Fehler'}"
    status = lid_mode_status()
    if status is not None and status != bool(enabled):
        return False, "pmset hat den Deckel-Modus nicht übernommen."
    if enabled:
        return True, ("Deckel-Modus AN: Der Mac schläft auch bei zugeklapptem Deckel nicht ein. "
                      "Nur mit Netzteil und guter Belüftung verwenden!")
    return True, "Deckel-Modus AUS: Der Mac schläft beim Zuklappen wieder normal ein."


# =============================================================================
#  Autostart beim Anmelden (LaunchAgent)
# =============================================================================
def autostart_status() -> bool:
    return is_macos() and LAUNCH_AGENT_PATH.exists()


def _protected_folder(path: Path) -> Optional[str]:
    """Name des geschützten Ordners (Schreibtisch/Dokumente/Downloads), in dem `path` liegt."""
    try:
        rel = path.resolve().relative_to(Path.home().resolve())
    except (ValueError, OSError):
        return None
    first = rel.parts[0] if rel.parts else ""
    return first if first in _PROTECTED_DIRS else None


def _app_bundle_ok(bundle: Path) -> bool:
    return (bundle / "Contents" / "MacOS" / "GoldScalper").is_file()


def set_autostart(enabled: bool, python_path: str, server_path: str,
                  app_bundle: Optional[str] = None) -> Tuple[bool, str]:
    """Ein: LaunchAgent-plist schreiben (startet beim nächsten Anmelden).
    Aus: plist löschen. Der laufende Server wird dabei nicht angetastet.

    Ist die App (~/Applications/Gold Scalper.app) installiert, startet der LaunchAgent
    sie über LaunchServices (`open -g -j -a … --args --hintergrund`): So gilt die
    macOS-Ordnerfreigabe der App (z. B. für „Downloads“) auch beim Autostart, und es
    öffnet sich kein Fenster. Ohne App wird Python direkt gestartet (wie bisher)."""
    if not is_macos():
        return False, "Autostart beim Anmelden ist nur auf dem Mac verfügbar."
    path = LAUNCH_AGENT_PATH
    if not enabled:
        try:
            if path.exists():
                path.unlink()
        except OSError as exc:
            return False, f"Autostart konnte nicht ausgeschaltet werden: {exc}"
        return True, "Autostart beim Anmelden ausgeschaltet."

    server = Path(server_path).resolve()
    workdir = server.parent
    bundle = Path(app_bundle) if app_bundle else APP_BUNDLE_PATH
    env = {
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
        "COLUMNS": "160",          # wie der App-Starter: breitere Zeilen im app.log
        "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin",
    }
    note = ""
    if _app_bundle_ok(bundle):
        logdir = APP_LOG_DIR
        plist = {
            "Label": LAUNCH_AGENT_LABEL,
            "ProgramArguments": ["/usr/bin/open", "-g", "-j", "-a", str(bundle), "--args", "--hintergrund"],
            "RunAtLoad": True,
            "WorkingDirectory": str(Path.home()),
            "StandardOutPath": str(logdir / "autostart.log"),
            "StandardErrorPath": str(logdir / "autostart.log"),
            "ProcessType": "Interactive",
            "LimitLoadToSessionType": "Aqua",
            "EnvironmentVariables": env,
        }
    else:
        protected = _protected_folder(workdir)
        logdir = APP_LOG_DIR if protected else workdir / "logs"
        plist = {
            "Label": LAUNCH_AGENT_LABEL,
            "ProgramArguments": [str(python_path), str(server), "--no-browser"],
            "RunAtLoad": True,
            "WorkingDirectory": str(workdir),
            "StandardOutPath": str(logdir / "app.log"),
            "StandardErrorPath": str(logdir / "app.log"),
            "ProcessType": "Interactive",
            "LimitLoadToSessionType": "Aqua",
            "EnvironmentVariables": env,
        }
        if protected:
            note = (f" Achtung: Der Projektordner liegt in „{protected}“ – dort blockiert macOS den Autostart "
                    "oft. Bitte einmal 'bash install_app.sh' ausführen (dann startet der Autostart über die "
                    "App) oder den Ordner z. B. nach ~/GoldScalper verschieben.")
    try:
        logdir.mkdir(parents=True, exist_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "wb") as fh:
            plistlib.dump(plist, fh)
        os.replace(tmp, path)
    except OSError as exc:
        return False, f"Autostart konnte nicht eingerichtet werden: {exc}"
    return True, "Autostart an: Die App startet nach dem Anmelden automatisch im Hintergrund." + note


# =============================================================================
#  App-Fenster
# =============================================================================
def _browser_candidates() -> List[str]:
    out = []
    for base in ("/Applications", str(Path.home() / "Applications")):
        for name in _BROWSERS:
            out.append(os.path.join(base, name))
    return out


def open_app_window(url: str) -> bool:
    """Öffnet die Oberfläche als eigenes App-Fenster (Chromium-Browser mit --app),
    sonst im Standard-Browser. Unter Linux wird nur die Adresse geloggt."""
    if not is_macos():
        log.info("Oberfläche: %s (Fenster wird nur auf dem Mac automatisch geöffnet)", url)
        return False
    for app in _browser_candidates():
        if not os.path.isdir(app):
            continue
        try:
            proc = subprocess.Popen(["open", "-na", app, "--args", f"--app={url}", "--window-size=1500,950"],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, close_fds=True)
            _reap(proc)
            return True
        except OSError as exc:
            log.debug("Browser %s nicht startbar: %s", app, exc)
    try:
        proc = subprocess.Popen(["open", url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, close_fds=True)
        _reap(proc)
        return True
    except OSError as exc:
        log.warning("Browser konnte nicht geöffnet werden (%s) - bitte %s manuell öffnen", exc, url)
        return False
