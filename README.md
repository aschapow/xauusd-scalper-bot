# XAUUSD Scalper (MT5 Demo, macOS)

Latenzoptimierter Micro-Breakout-Scalper für Gold (XAUUSD) auf einem **MetaTrader 5 Demo-Konto**.
Asynchron (`asyncio`), jede Order als **Bracket-Order** (SL + TP im selben Request), optionaler
Trailing Stop, farbiges Logging mit Millisekunden-Zeitstempeln und Live-Dashboard.

> ⚠️ Nur für Demo-/Paper-Trading. Der Bot verweigert den Start auf Echtgeld-Konten
> (`REQUIRE_DEMO_ACCOUNT=true`). Keine Gewinn-Garantie. Scalping-Ergebnisse hängen stark von
> Spread, Slippage und Broker-Ausführung ab.

## Desktop-App (ohne Terminal)

Statt `bash start.sh` im Terminal gibt es eine richtige Mac-App: **Gold Scalper** – ein
Retro-Trading-Terminal im Stil der Börsenmonitore der 80er/90er (leuchtende Phosphor-Schrift,
Scanlines, Laufband, F-Tasten-Leiste). Ein Doppelklick genügt, das Terminal wird nicht mehr gebraucht.

### Einmalig installieren

```bash
cd ~/Downloads/xauusd-scalper-bot   # bzw. ~/GoldScalper nach dem ersten Umzug
bash setup_mac.sh      # richtet alles ein und legt ganz am Ende auch die App an
bash install_app.sh    # ... oder nur die App anlegen/erneuern (wenn setup_mac.sh schon gelaufen ist)
```

**Umzug nach `~/GoldScalper`:** macOS sperrt per Doppelklick gestarteten Apps den Zugriff auf
„Downloads“, „Schreibtisch“, „Dokumente“ und iCloud Drive (Fehler *Operation not permitted*).
Liegt der Bot dort, verschiebt `install_app.sh` ihn deshalb automatisch nach `~/GoldScalper` –
inklusive Python-Umgebung, MT5-Brücke, Zugangsdaten, Einstellungen und Logs; ein Terminal-Kurzbefehl
wie `alias bot=...` in `~/.zshrc` wird mit umgestellt (Sicherung: `~/.zshrc.goldscalper.bak`).
Anderer Zielordner: `GOLD_SCALPER_HOME=~/MeinOrdner bash install_app.sh`; Umzug verhindern:
`bash install_app.sh --hierlassen`. Danach im Terminal immer `cd ~/GoldScalper`.

**Updates einspielen:** neue ZIP-Datei nach `~/GoldScalper` entpacken und dort die App neu bauen:
`unzip -o ~/Downloads/<update>.zip -d ~/GoldScalper && cd ~/GoldScalper && bash install_app.sh`.
(Wird ein Update versehentlich wieder nach Downloads entpackt, übernimmt `install_app.sh` nur die
Programmdateien nach `~/GoldScalper` – Zugangsdaten, Einstellungen und Journal bleiben erhalten.)

Danach gibt es **„Gold Scalper“** als Symbol auf dem Schreibtisch (Alias) und in
`~/Applications` (Ordner „Programme“ im Benutzerordner – auch über Launchpad und Spotlight zu
finden). Tipp: Die App von dort ins Dock ziehen.

### Starten

1. MetaTrader 5 öffnen, im Demo-Konto einloggen und **Algo Trading** einschalten.
2. **Doppelklick auf „Gold Scalper“.** Der Bot-Server startet unsichtbar im Hintergrund und das
   Trading-Terminal öffnet sich – als eigenes App-Fenster, wenn Google Chrome, Brave oder Edge
   installiert ist, sonst im Standard-Browser (Safari).
3. **F5 START** – die MT5-Brücke wird automatisch mitgestartet.

* Meldet die App „macOS erlaubt Gold Scalper keinen Zugriff …“, liegt der Bot noch in einem
  gesperrten Ordner → einmal `bash install_app.sh` im Terminal ausführen (zieht nach `~/GoldScalper` um).
* **Fenster schließen ≠ Bot stoppen:** Der Bot arbeitet im Hintergrund weiter. Ein erneuter
  Doppelklick öffnet das Fenster wieder. Ganz beenden: **F12 „App beenden“** (oder ⌥ Q) in der App.
* Klappt der Start nicht, zeigt die App eine Meldung mit den letzten Zeilen aus `logs/app.log`
  (Knopf „Log anzeigen“).
* Die Oberfläche läuft lokal unter `http://127.0.0.1:8765` und ist nur auf diesem Mac erreichbar.
* Nicht gleichzeitig `bash start.sh` **und** die App handeln lassen – sonst laufen zwei Bots auf demselben Konto.

### Funktionen

| Bereich | Was du damit machst |
|---|---|
| Steuerpult | **F5** Start · **F6** Pause/Weiter · **F7** Stop · **F8** Kaufen · **F9** Verkaufen · **F10** PANIK (pausieren + alle Bot-Positionen schließen) – manuelle Trades und Panik mit Sicherheitsabfrage |
| Live-Anzeigen | Bid/Ask mit Spread, 15-Minuten-Chart mit Ein-/Ausstiegen und SL/TP-Linien, Equity-Kurve, Konto (Balance, Equity, Floating, heute), Signalstärke beider Modelle, offene Positionen, Trade-Journal, Statistik (Trefferquote, Profit-Faktor, Latenz), Log-Konsole, Weltuhren + aktive Börsensitzung, Laufband |
| Einstellungen (**F2**) | Verbindung (MT5 oder Simulator), Strategie (Adaptiv / klassischer Breakout), Handelszeiten, Mindest-Signalstärke, Pause nach einem Trade, Positionsgröße (max. Margin oder feste Lots), Kapital-Untergrenze, Tagesverlust-Limit, **Tagesziel** (Feierabend bei Gewinn X), Spread-Grenzen, Einstand / Trailing-Stop / Zeit-Stopp |
| App & Mac | Bot beim Öffnen starten, automatischer Neustart nach Absturz/Verbindungsverlust, Mac wach halten, **Deckel-Modus**, macOS-Mitteilungen bei Trades, Retro-Pieptöne, Autostart beim Anmelden, Farbschema (Phosphor Grün / Bernstein / Eisblau), Röhrenmonitor-Effekte |
| Export (**F3**) | alle abgeschlossenen Trades als CSV für Excel/Numbers |
| Hilfe (**F1**) | alle Tasten und Anzeigen kurz erklärt |

Auf dem MacBook die F-Tasten mit gedrückter `fn`-Taste benutzen – oder einfach ⌥ + Zahl.
Einstellungen werden in `settings.json` im Projektordner gespeichert. Die Zugangsdaten bleiben in
`.env` und werden in der Oberfläche nie angezeigt.

### Weiterlaufen bei zugeklapptem Deckel

Normalerweise schläft ein MacBook beim Zuklappen ein – und der Bot mit ihm. Dafür gibt es unter
**F2 → App & Mac** zwei Schalter:

* **Mac wach halten** (Standard: an) – verhindert den Ruhezustand, solange der Bot läuft
  (`caffeinate`). Der Bildschirm darf ausgehen, das gilt aber **nur bei offenem Deckel**.
* **Weiterlaufen bei zugeklapptem Deckel** (Deckel-Modus) – schaltet den Ruhezustand systemweit ab
  (`pmset -a disablesleep 1`). macOS fragt dafür einmal nach deinem **Administrator-Passwort**.
  Solange der Deckel-Modus aktiv ist, steht oben rechts in der Kopfzeile **„☾ DECKEL AN“**
  (sonst „☀ WACH“, solange der Mac wach gehalten wird).

> **Warnung – Hitze und Strom:** Zugeklappt kann ein MacBook seine Wärme schlechter abgeben.
> Den Deckel-Modus nur **mit angeschlossenem Netzteil** und auf einer **harten, freien Unterlage**
> verwenden – nie in Tasche oder Rucksack, nicht auf Bett, Sofa oder Decke. Ohne Netzteil ist der
> Akku schnell leer (und dann stoppt der Bot trotzdem).
>
> Der Deckel-Modus bleibt eingeschaltet, bis du ihn in den Einstellungen wieder ausschaltest – auch
> nach dem Beenden der App schläft der Mac beim Zuklappen dann nicht mehr ein. Notfalls im Terminal
> zurücksetzen: `sudo pmset -a disablesleep 0`

MetaTrader 5 muss natürlich ebenfalls geöffnet und eingeloggt bleiben.

### Autostart beim Anmelden

**F2 → App & Mac → „Beim Anmelden starten“** startet Gold Scalper nach jeder Anmeldung am Mac
unsichtbar im Hintergrund (ohne Fenster) – das Fenster öffnest du wie gewohnt per Doppelklick.
Der Autostart startet dafür die installierte App, damit die macOS-Freigabe für den Projektordner
(z. B. „Downloads“) auch beim Anmelden gilt. Noch sicherer: den Projektordner nicht in „Downloads“,
„Schreibtisch“ oder „Dokumente“ liegen lassen, sondern z. B. nach `~/GoldScalper` verschieben und
dort einmal `bash install_app.sh` ausführen.

### Projektordner verschoben?

Die App merkt sich beim Installieren den Pfad dieses Ordners. Nach dem Verschieben oder Umbenennen
einfach im neuen Ordner noch einmal `bash install_app.sh` ausführen (ein eingeschalteter Autostart
wird dabei automatisch mit umgestellt). Sonst meldet die App beim Öffnen „Projektordner nicht gefunden“.

### App und Autostart entfernen

```bash
bash install_app.sh --entfernen
```

Das beendet die laufende App und löscht `~/Applications/Gold Scalper.app`, das Schreibtisch-Symbol
und den Autostart-Eintrag `~/Library/LaunchAgents/com.goldscalper.app.plist`. Der Projektordner mit
Bot, Einstellungen und Logs bleibt erhalten. Von Hand geht es auch: in der App zuerst
**F2 → „Beim Anmelden starten“** und den **Deckel-Modus** ausschalten, mit **F12** beenden, dann
die App aus `~/Applications` und das Symbol vom Schreibtisch in den Papierkorb ziehen.

### Ohne App aus dem Terminal

```bash
.venv/bin/python app_server.py   # gleiche Oberfläche, öffnet das Fenster automatisch
bash start.sh                    # klassisches Text-Dashboard (funktioniert weiterhin)
```

## Dateien

| Datei | Zweck |
|---|---|
| `config.py` | Lädt und validiert Parameter aus `.env` |
| `.env.example` | Vorlage für Zugangsdaten, Lot-Größe, SL/TP, Strategie |
| `mt5_bridge.py` | MT5-Schnittstelle: native API, mt5linux, eigene Socket-Brücke, Simulator |
| `strategy.py` | Tick-Loop, Breakout-Detektor (O(1)), Bracket-Ausführung, Trailing, Statistik |
| `logger.py` | rich-Logger mit ms-Timestamps + Datei-Log |
| `main.py` | Einstieg, Live-Dashboard, sauberer Shutdown (Strg+C / SIGTERM) |
| `app_server.py` | Desktop-App: lokaler Server (nur 127.0.0.1) für die Oberfläche |
| `bot_runtime.py` | Desktop-App: startet/überwacht Brücke + Bot, liefert Live-Daten |
| `settings.py` | Desktop-App: Einstellungen (`settings.json`) |
| `macos.py` | Mac-Helfer: Mitteilungen, Wachhalten, Deckel-Modus, Autostart, App-Fenster |
| `web/` | Retro-Oberfläche (HTML/CSS/JS, ohne externe Bibliotheken) |
| `install_app.sh` | Baut „Gold Scalper.app“ + Schreibtisch-Symbol (`--entfernen` zum Deinstallieren) |
| `make_icon.py` | Zeichnet das Pixel-Art-App-Symbol (reines Python) |

## Schnellstart auf dem Mac (automatisch)

```bash
cd ~/GoldScalper      # vor dem ersten install_app.sh: ~/Downloads/xauusd-scalper-bot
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
