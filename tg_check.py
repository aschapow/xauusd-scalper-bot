from __future__ import annotations

# tg_check.py - Telegram-Selbsttest für den Gold Scalper (nur lesen, ändert nichts).
#
#     cd ~/GoldScalper && .venv/bin/python tg_check.py
#
# Prüft: installierte Version, laufende App(s), Einstellungen (Token wird NIE angezeigt),
# Internet/Zertifikate, Bot-Token (getMe), Webhook, wartende Nachrichten, Testnachricht an deinen
# Chat und die letzten Telegram-Zeilen im Protokoll. Am Ende steht eine Diagnose auf Deutsch.

import json
import os
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
API = "https://api.telegram.org/bot{token}/{method}"
TOKEN_RX = re.compile(r"^\d{5,12}:[A-Za-z0-9_-]{30,64}$")
problems: List[str] = []
hints: List[str] = []


def line(label: str, value: str) -> None:
    print(f"  {label:<28} {value}")


def ssl_context() -> ssl.SSLContext:
    try:
        sys.path.insert(0, str(HERE))
        from news import _make_ssl_context
        return _make_ssl_context()
    except Exception:
        return ssl.create_default_context()


def call(token: str, method: str, payload: Optional[Dict[str, Any]] = None,
         ctx: Optional[ssl.SSLContext] = None, timeout: float = 15.0) -> Tuple[int, Dict[str, Any], str]:
    """(HTTP-Status, JSON, Fehlertext) – der Token taucht nie in Ausgaben auf."""
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(API.format(token=token, method=method), data=data, method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "GoldScalper-tg_check"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}"), ""
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8") or "{}")
        except Exception:
            body = {}
        return exc.code, body, str(body.get("description") or exc.reason)
    except Exception as exc:  # Netzwerk / Zertifikat
        text = f"{type(exc).__name__}: {exc}".replace(token, "<TOKEN>") if token else f"{type(exc).__name__}: {exc}"
        return 0, {}, text[:200]


def mask_chat(c: Any) -> str:
    s = str(c)
    return s if len(s) <= 4 else s[:2] + "…" + s[-2:]


def main() -> int:
    print("\n=== Gold Scalper – Telegram-Check ===\n")
    # 1) Version
    tg = HERE / "tg_notify.py"
    src = tg.read_text(encoding="utf-8") if tg.exists() else ""
    v41 = "_updates_loop" in src
    line("Projektordner", str(HERE))
    line("Telegram-Modul", "fehlt!" if not src else ("neu (4.1+, antwortet auf /status)" if v41 else "ALT (4.0)"))
    if not src:
        problems.append("tg_notify.py fehlt – das Update ist nicht vollständig entpackt.")
    elif not v41:
        problems.append("Es läuft noch der alte Telegram-Code (4.0). Bitte Update 4.1 entpacken und "
                        "install_app.sh ausführen.")
    line("Python", sys.version.split()[0])

    # 2) Laufende App(s)
    try:
        ps = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        ps = ""
    servers = [l.strip() for l in ps.splitlines() if "app_server.py" in l and "tg_check" not in l]
    line("Laufende App-Server", str(len(servers)))
    for s in servers[:4]:
        cmd = s.split(None, 1)[1] if " " in s else s
        print(f"      · {cmd[:150]}")
    if not servers:
        problems.append("Die App läuft gerade nicht – Telegram funktioniert nur, solange die App läuft "
                        "(Schreibtisch-Symbol „Gold Scalper“ doppelklicken).")
    elif len(servers) > 1:
        problems.append(f"Die App läuft {len(servers)}× gleichzeitig – dann stören sich die Telegram-Abfragen. "
                        "Im Terminal: pkill -f app_server.py  und danach die App einmal neu öffnen.")
    other = [s for s in servers if str(HERE) not in s and "app_server.py" in s and "/" in s]
    if other and len(servers) >= 1:
        hints.append("Mindestens ein App-Server läuft aus einem ANDEREN Ordner (alte Kopie?) – siehe Liste oben.")

    # 3) Einstellungen
    spath = Path(os.environ.get("GOLD_SCALPER_SETTINGS") or HERE / "settings.json")
    try:
        settings = json.loads(spath.read_text(encoding="utf-8"))
    except FileNotFoundError:
        settings = {}
        problems.append(f"Keine Einstellungen gefunden ({spath}) – Telegram wurde in der App noch nie gespeichert.")
    except Exception as exc:
        settings = {}
        problems.append(f"Einstellungen nicht lesbar ({type(exc).__name__}).")
    app = settings.get("app") if isinstance(settings.get("app"), dict) else {}
    enabled = bool(app.get("telegram_enabled"))
    token = str(app.get("telegram_token") or "").strip()
    chat = str(app.get("telegram_chat_id") or "").strip()
    line("Telegram eingeschaltet", "ja" if enabled else "NEIN")
    if not enabled:
        problems.append("Telegram ist in den Einstellungen aus – Einstellungen → Telegram → Schalter an → Speichern.")
    if not token:
        line("Bot-Token", "fehlt")
        problems.append("Kein Bot-Token gespeichert – Token aus @BotFather in Einstellungen → Telegram einfügen.")
    else:
        fmt_ok = bool(TOKEN_RX.match(token))
        line("Bot-Token", f"gespeichert ({len(token)} Zeichen, Format {'ok' if fmt_ok else 'FALSCH'})")
        if not fmt_ok:
            problems.append("Der gespeicherte Token hat nicht das Format 123456789:AA… – bitte in @BotFather mit "
                            "/mybots → Bot → API Token den Token komplett kopieren (ohne Leerzeichen/Zeilenumbruch).")
    line("Chat-ID", mask_chat(chat) if chat else "leer (wird beim ersten „Hallo“ erkannt)")
    if chat and not re.match(r"^-?\d{1,20}$", chat):
        problems.append(f"Im Feld Chat-ID steht „{chat[:20]}“ – das ist keine Chat-ID. Feld leeren und speichern.")

    # 4) Internet + Bot
    ctx = ssl_context()
    if token:
        st, body, err = call(token, "getMe", ctx=ctx)
        if st == 0:
            line("Verbindung zu Telegram", f"FEHLER – {err}")
            if "CERTIFICATE" in err.upper() or "SSL" in err.upper():
                problems.append("Zertifikatsfehler: Python findet keine Stammzertifikate. Im Terminal: "
                                "cd ~/GoldScalper && .venv/bin/python -m pip install --upgrade certifi  – danach "
                                "die App neu starten.")
            else:
                problems.append(f"Telegram ist nicht erreichbar ({err}). Internet/Firewall/VPN prüfen.")
        elif st in (401, 404):
            line("Bot-Token", "UNGÜLTIG (Telegram kennt ihn nicht)")
            problems.append("Telegram lehnt den Token ab – in @BotFather /mybots → deinen Bot → API Token öffnen und "
                            "den Token neu kopieren (oder /revoke und den neuen nehmen).")
        elif body.get("ok"):
            name = (body.get("result") or {}).get("username") or "?"
            line("Bot", f"@{name} (Token gültig)")
            hints.append(f"Schreib in Telegram genau diesem Bot: @{name}")
            st2, wh, _ = call(token, "getWebhookInfo", ctx=ctx)
            url = (wh.get("result") or {}).get("url") if wh.get("ok") else None
            line("Webhook", "keiner (gut)" if not url else "GESETZT – stört die App")
            if url:
                problems.append("Am Bot ist ein Webhook eingetragen. Die neue App (4.1) entfernt ihn automatisch; "
                                "mit der alten Version funktioniert der Bot so nicht.")
            st3, up, err3 = call(token, "getUpdates", {"timeout": 0, "allowed_updates": ["message"]}, ctx=ctx)
            if st3 == 409:
                line("Nachrichten-Abfrage", "die App fragt gerade selbst ab (gut)")
            elif up.get("ok"):
                res = up.get("result") or []
                line("Wartende Nachrichten", str(len(res)))
                for u in res[-5:]:
                    m = u.get("message") or {}
                    c = m.get("chat") or {}
                    age = int(time.time() - float(m.get("date") or time.time()))
                    print(f"      · Chat {mask_chat(c.get('id'))} ({c.get('type')}), vor {age // 60} Min: "
                          f"{str(m.get('text') or '')[:30]!r}")
                senders = {str((u.get("message") or {}).get("chat", {}).get("id")) for u in res
                           if (u.get("message") or {}).get("chat")}
                if chat and senders and chat not in senders:
                    problems.append("Deine Nachrichten kommen aus einem anderen Chat als dem gespeicherten. Feld "
                                    "Chat-ID in den Einstellungen leeren, speichern und dem Bot erneut „Hallo“ "
                                    "schreiben.")
                if res and servers and v41:
                    problems.append("Es warten Nachrichten an den Bot, aber die App holt sie nicht ab – läuft "
                                    "die App mit eingeschaltetem Telegram? (siehe Protokoll unten)")
                if not res and not chat:
                    hints.append("Noch keine Nachricht beim Bot angekommen: Bot in Telegram öffnen, „Starten“ "
                                 "tippen bzw. „Hallo“ schreiben (an den Bot oben, nicht an @BotFather).")
            if chat and re.match(r"^-?\d{1,20}$", chat):
                st4, sm, err4 = call(token, "sendMessage", {"chat_id": chat, "text": "🔧 Telegram-Check: Diese "
                                     "Testnachricht kommt vom Gold Scalper."}, ctx=ctx)
                if sm.get("ok"):
                    line("Testnachricht", "GESENDET – sieh in Telegram nach")
                else:
                    line("Testnachricht", f"FEHLER {st4}: {err4}")
                    problems.append(f"Senden an die gespeicherte Chat-ID scheitert ({err4}). Feld Chat-ID in den "
                                    "Einstellungen leeren, speichern und dem Bot „Hallo“ schreiben.")

    # 5) Protokoll
    logs = [HERE / "logs" / "app.log", Path.home() / "Library" / "Logs" / "Gold Scalper" / "app.log",
            HERE / "logs" / "scalper.log"]
    found = []
    for lp in logs:
        try:
            with open(lp, "r", encoding="utf-8", errors="replace") as fh:
                for l in fh.readlines()[-4000:]:
                    if "Telegram" in l or "telegram" in l:
                        found.append(l.rstrip()[:180])
        except OSError:
            continue
    print("\n  Letzte Telegram-Zeilen im Protokoll:")
    for l in found[-12:] or ["    (keine – die App hat Telegram noch nie gestartet)"]:
        safe = l.replace(token, "<TOKEN>") if token else l
        print("    " + safe)

    # 6) Diagnose
    print("\n=== Diagnose ===")
    if problems:
        for i, p in enumerate(problems, 1):
            print(f"  {i}. {p}")
    else:
        print("  Keine Fehler gefunden.")
    for h in hints:
        print(f"  → {h}")
    print("\nDiese Ausgabe kannst du komplett an Claude schicken (der Token ist nicht enthalten).\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
