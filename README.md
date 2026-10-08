# XAUUSD Scalper (MT5 Demo, macOS)

Latenzoptimierter Micro-Breakout-Scalper für Gold (XAUUSD) auf einem **MetaTrader 5 Demo-Konto**.
Asynchron (`asyncio`), jede Order als **Bracket-Order** (SL + TP im selben Request), optionaler
Trailing Stop, farbiges Logging mit Millisekunden-Zeitstempeln und Live-Dashboard.

> ⚠️ Nur für Demo-/Paper-Trading. Der Bot verweigert den Start auf Echtgeld-Konten
> (`REQUIRE_DEMO_ACCOUNT=true`). Keine Gewinn-Garantie. Scalping-Ergebnisse hängen stark von
> Spread, Slippage und Broker-Ausführung ab.

## Dateien

| Datei | Zweck |
|---|---|
| `config.py` | Lädt und validiert Parameter aus `.env` |
| `.env.example` | Vorlage für Zugangsdaten, Lot-Größe, SL/TP, Strategie |
| `mt5_bridge.py` | MT5-Schnittstelle: native API, mt5linux, eigene Socket-Brücke, Simulator |
| `strategy.py` | Tick-Loop, Breakout-Detektor (O(1)), Bracket-Ausführung, Trailing, Statistik |
| `logger.py` | rich-Logger mit ms-Timestamps + Datei-Log |
| `main.py` | Einstieg, Live-Dashboard, sauberer Shutdown (Strg+C / SIGTERM) |

## Schnellstart auf dem Mac (automatisch)

```bash
cd ~/Downloads/xauusd-scalper-bot
bash setup_mac.sh     # einmalig: Python-Pakete, Wine der MT5-App finden, Windows-Python + MetaTrader5 installieren
bash start.sh         # jedes Mal: startet MT5-Brücke + Bot, Strg+C beendet beides
bash start.sh --sim   # Test ohne MT5 (Simulator)
bash start.sh --nacht # Nachtbetrieb: Mac bleibt wach, automatischer Neustart bei Abbruch
bash start.sh --test  # ein Test-Trade: BUY 0.01 Lot, 3 Minuten halten, dann automatisch schließen
```

Vorher MetaTrader 5 öffnen, im Demo-Konto einloggen und **Algo Trading** einschalten.
Zugangsdaten stehen in `.env` (`MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER`).

## Schnellstart (manuell)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env

# 1) Trockentest ohne MetaTrader (Tick-Simulator):
MT5_BACKEND=sim python main.py

# 2) Live gegen das MT5-Demo-Konto (nach Einrichtung der Brücke, siehe unten):
python main.py
```

## MetaTrader 5 auf macOS anbinden

Das offizielle `MetaTrader5`-Python-Paket ist eine Windows-DLL und lässt sich im nativen
macOS-Python nicht importieren. Der Bot probiert bei `MT5_BACKEND=auto` daher nacheinander:

1. **native**: `import MetaTrader5` (klappt unter Windows bzw. wenn `main.py` selbst im Wine-Python läuft)
2. **mt5linux**: rpyc-Brücke (`pip install mt5linux`)
3. **socket**: eingebaute JSON/TCP-Brücke, ohne zusätzliche Abhängigkeiten

### Empfohlen: eingebaute Socket-Brücke

MetaTrader 5 läuft auf dem Mac in einer Wine-Umgebung (offizielle MT5-Mac-App, CrossOver oder
Wine). Darin wird ein **Windows-Python** installiert, das als Brücke dient:

```bash
# Wine-Prefix der MT5-Installation (offizielle Mac-App):
export WINEPREFIX="$HOME/Library/Application Support/net.metaquotes.wine.metatrader5"

# Windows-Python (z. B. 3.11 x64) in denselben Prefix installieren:
wine python-3.11.9-amd64.exe /quiet InstallAllUsers=1 PrependPath=1
wine python -m pip install MetaTrader5

# Brücke starten (MT5-Terminal muss laufen und eingeloggt sein):
wine python mt5_bridge.py serve --port 18813
```

Dann in einem zweiten Terminal (natives macOS-Python): `python main.py`
(`MT5_BACKEND=auto` oder `socket`).

### In MT5 aktivieren

* Extras → Optionen → Expert Advisors → *Algorithmischen Handel erlauben*
* Button **Algo Trading** in der Toolbar einschalten (grün)
* XAUUSD wird vom Bot automatisch im Market Watch aktiviert; abweichende Broker-Namen
  (`XAUUSD.m`, `XAUUSDm`, `GOLD`) werden erkannt.

## Strategie (STRATEGY_MODE=adaptive, Standard)

| Sitzung (automatisch, Sommer-/Winterzeit-fest) | Verhalten |
|---|---|
| Nacht (Asien) | Mean-Reversion bevorzugt, Ausbrüche nur mit starker Bestätigung, Spread darf bis 35 % des Ziels kosten |
| Tag (London) | Breakout/Momentum, schnelle Minuten-Trades |
| Tag (London + New York) | Breakout am stärksten gewichtet, engster Zeit-Stopp |
| Abend (New York) | Mischung beider Modelle |
| Rollover (17:00 NY) / Wochenende | keine neuen Einstiege |

* **Indikatoren** (`indicators.py`, O(1) pro Tick): ATR(14) auf M1, Bollinger-Z(20), Kaufman
  Efficiency Ratio (Trend vs. Seitwärts), Momentum-Z-Score, Tick-Richtungs-Ungleichgewicht,
  EMA 15 s / 90 s, Spread-Mittel und -Z-Score. Beim Start werden 150 M1-Kerzen aus MT5 geladen.
* **Modelle** (`signals.py`): Breakout/Momentum und Mean-Reversion liefern Scores 0..1, das
  Sitzungsprofil (`regime.py`) gewichtet sie; gehandelt wird nur das stärkste Signal über der
  Mindest-Signalstärke.
* **Spread**: entscheidend ist Spread ÷ Kursziel (hoher Nacht-Spread ist ok, wenn die Volatilität
  passt); kurzfristige Spread-Spitzen werden übersprungen; `MAX_SPREAD_POINTS` ist nur die harte Obergrenze.
* **Risiko**: SL/TP aus ATR, Einstand ab x·R, ATR-Trailing, Zeit-Stopp für stagnierende Trades.
* **Kapitalschutz** (`EQUITY_STOP`, Standard 0): Lot wird so begrenzt, dass ein SL das Konto nie
  unter die Grenze bringt; wird sie erreicht, schließt der Bot alles und handelt nicht mehr.

## Strategie (STRATEGY_MODE=breakout)

* Rollierendes Hoch (max. Ask) / Tief (min. Bid) der letzten `BREAKOUT_WINDOW_SEC` Sekunden.
* `Ask > Hoch + BREAKOUT_BUFFER` → **BUY**, `Bid < Tief − BREAKOUT_BUFFER` → **SELL**.
* Filter: Warm-up (Fenster voll + `MIN_TICKS_IN_WINDOW`), `MIN_RANGE`, `MAX_SPREAD_POINTS`,
  `COOLDOWN_SEC`, `MAX_OPEN_POSITIONS` (zählt alle Positionen auf dem Symbol), `DAILY_LOSS_LIMIT`.
* Order: Market-Execution mit `sl`/`tp` im selben `order_send`-Request. Der SL-Abstand wird bei
  Bedarf auf den Broker-Mindestabstand (`stops_level` + Spread) angehoben. Nach dem Fill prüft
  `ensure_protected()`, dass SL **und** TP gesetzt sind, setzt sie sonst nach oder schließt die
  Position sofort.
* Trailing Stop: ab `TRAILING_START` Gewinn wird der SL im Abstand `TRAILING_DISTANCE` nachgezogen,
  nur in Gewinnrichtung und nur in Schritten ≥ `TRAILING_STEP`.

## Latenz

Jede Ausführung loggt `Tick empfangen → Order platziert in X ms` sowie die reine
`order_send`-Roundtrip-Zeit. Alle MT5-Aufrufe laufen über einen dedizierten Worker-Thread, die
asyncio-Loop blockiert nie. `TICK_POLL_INTERVAL_MS` steuert die Polling-Frequenz (Standard 2 ms).
