# XAUUSD Scalper (MT5 Demo, macOS)

Scalper für Gold (XAUUSD) auf einem **MetaTrader 5 Demo-Konto**. Asynchron (`asyncio`), jede
Order als **Bracket-Order** (SL + TP im selben Request), Positionsgröße nach Risiko, Vorsichtsstufen
mit Trade-Limits und Verlust-Bremse, News-Filter (Wirtschaftskalender, Schlagzeilen, Trump-Posts),
Desktop-App und Text-Dashboard.

> ⚠️ Nur für Demo-/Paper-Trading. Der Bot verweigert den Start auf Echtgeld-Konten
> (`REQUIRE_DEMO_ACCOUNT=true`). **Keine Gewinn-Garantie** – auch die vorsichtigen Einstellungen
> begrenzen nur Verluste, sie machen aus einer Strategie ohne Vorteil keine profitable. Im
> Rücktest auf 5 Tagen echter Gold-Minutenkerzen (`backtest.py`) hatten die Signale **keinen
> Vorteil**; die neue Positionsgröße hat den Verlust pro Stop-Loss aber von mehreren hundert auf
> ca. 10–15 € begrenzt. Scalping-Ergebnisse hängen stark von Spread, Slippage und Broker-Ausführung ab.

## Neu in Version 5 – Lernen aus Erfahrung (+ optionale KI-Analyse)

* Der Bot **lernt nebenbei aus jedem Signal**: Jedes bestätigte Signal wird ohne Geld mitverfolgt –
  zusätzlich mit 20 Varianten von Stop-Loss und Ziel. Daraus lernt er je Methode, in welcher Lage
  (Sitzung, Trend, Schwankung, Spread, News, Konsens) sie gewinnt oder verliert und welche SL/TP-Größe
  besser gewesen wäre. Details unter [Lernen aus Erfahrung](#lernen-aus-erfahrung).
* Gelerntes macht ihn **nur wählerischer** und passt SL/TP in festen Grenzen an – es erhöht nie den
  Einsatz und hebelt keine Schutzregel aus. Dashboard-Karte **Lernen** zeigt, was er gelernt hat.
* Optional: **KI-Analyse mit Claude** (eigener API-Schlüssel nötig) – einmal täglich bzw. auf Knopfdruck
  eine verständliche Auswertung auf Deutsch mit Vorschlägen für deine Einstellungen (auch per Telegram).

## Neu in Version 4 – genaue News-Pausen, 14 Methoden, Telegram

* **News-Pause je nach Schwere der Meldung** statt pauschal 15 Minuten: Jede wichtige Schlagzeile bekommt
  einen Schweregrad 0–10 und daraus eine eigene Pausenlänge (z. B. Huthi-Angriff auf einen Tanker 2 Min,
  Raketen Iran → Israel 4 Min, Angriff Russland → Deutschland 10 Min, Kriegserklärung zwischen
  Großmächten 51 Min). Viele Schlagzeilen kurz hintereinander: nur noch 2–3 Min. Kalendertermine je nach
  Bedeutung (CPI/NFP/Fed voll, weniger wichtige kürzer). Die Liste zeigt bei jeder Meldung „Pause x Min“.
* **Acht neue Methoden** (zusammen 14): Liquiditäts-Sweep, Squeeze-Ausbruch, Trend-Dip (RSI-2),
  Sitzungs-Mittel, NY-Eröffnung, Marken-Abpraller, Inside-Bar (M5), RSI-Divergenz – plus **Konsens**:
  Zeigen mehrere Methoden in dieselbe Richtung, steigt der Score, Gegen-Signale senken ihn.
* **Dashboard**: News-Liste etwa doppelt so hoch, Methoden-Leiste kompakt mit **Auslöser**-Zeile
  (welche Methode den offenen/letzten Trade ausgelöst hat, warum, wer zugestimmt hat).
* **Telegram** aufs Handy: +/− je Trade, Bericht je Handelszone (Asien, Europa, USA) und Tagesbericht –
  siehe [Telegram](#telegram).

## Neu in Version 3 – mehr Methoden, Einsatz bis 100 %

* **Sechs Handelsmethoden** (v4: 14), ausgewählt nach Ursache (Tageszeit, Nachrichtenlage, Veröffentlichung):
  Ausbruch, Rückkehr zum Mittelwert, **Pullback im Trend**, **Asien-Range-Ausbruch** (London-Eröffnung),
  **News-Momentum** und **News-Fade** – Details unter [Methoden](#methoden-v3). Jede Methode muss sich
  einzeln im Schattenhandel bewähren; das Dashboard zeigt je Methode, warum sie gerade aktiv oder
  gesperrt ist.
* **Einsatz je Trade 0,1–100 %** (Dashboard → Steuerung, gilt für die laufende Sitzung, nach Stop wieder 1 %)
  und **Auto-Einsatz**: Der Bot darf bei im Schattenhandel nachgewiesener Stärke selbst erhöhen – höchstens
  bis zur Obergrenze aus Einstellungen → Risiko & Geld (Standard 5 %). Siehe
  [Einsatz bis 100 %](#einsatz-bis-100--und-auto-einsatz).

## Neu in Version 2 – „vorsichtiger handeln“

* **Sicherheits-Update beim ersten Start:** Stand die Positionsgröße auf „max“ (90 % der freien
  Margin ≈ 1,8 Lot – ein Stop-Loss kostete so 400–500 €), stellt die App einmalig auf
  **1 % Risiko pro Trade** um, setzt ein **Tagesverlust-Limit von 3 %** und die Vorsichtsstufe
  **„vorsichtig“**. Ein Hinweis-Banner erklärt das einmal („Verstanden“). Rückgängig machen kannst du
  es unter **Einstellungen → Risiko & Geld** (die `.env` mit deinen Zugangsdaten wird nicht verändert).
* **Weniger, aber bessere Trades:** Trendfilter (M15), Bestätigungszeit, Mindest-Chance/Risiko,
  max. Trades pro Stunde/Tag, Pause nach Verlust und nach Verlustserien, Schluss für den Tag nach
  3 Verlusten in Folge. Neue Signale werden zuerst ohne Geld „im Schatten“ mitverfolgt – ein Modell
  handelt erst echt, wenn es dort positiv abschneidet („lernt noch 3/8“).
* **News:** Vor wichtigen US-Terminen (Inflation, Arbeitsmarkt, Fed …) und nach Eilmeldungen oder
  Trump-Posts mit Markt-Bezug pausiert der Bot, bei unklarer Lage handelt er mit halbem Risiko.
* **Neues Design:** modernes Schwarz/Weiß-Dashboard (oder hell), keine Dauer-Animationen.
* **Kursabfrage einstellbar:** Einstellungen → App & Mac → Kursabfrage-Intervall (Standard 2 ms, 50 ms = kühler).

## Desktop-App (ohne Terminal)

Statt `bash start.sh` im Terminal gibt es eine richtige Mac-App: **Gold Scalper** – ein modernes
Trading-Dashboard in Schwarz/Weiß mit grünen/roten Akzenten (Kurs, Konto, Chart, Positionen,
Schutz, News). Ein Doppelklick genügt, das Terminal wird nicht mehr gebraucht.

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
   Dashboard öffnet sich – als eigenes App-Fenster, wenn Google Chrome, Brave oder Edge
   installiert ist, sonst im Standard-Browser (Safari).
3. **Start** (F5) – die MT5-Brücke wird automatisch mitgestartet.

* Meldet die App „macOS erlaubt Gold Scalper keinen Zugriff …“, liegt der Bot noch in einem
  gesperrten Ordner → einmal `bash install_app.sh` im Terminal ausführen (zieht nach `~/GoldScalper` um).
* **Fenster schließen ≠ Bot stoppen:** Der Bot arbeitet im Hintergrund weiter. Ein erneuter
  Doppelklick öffnet das Fenster wieder. Ganz beenden: **Menü → „App beenden“** (F12 oder ⌥ Q).
* Klappt der Start nicht, zeigt die App eine Meldung mit den letzten Zeilen aus `logs/app.log`
  (Knopf „Log anzeigen“).
* Die Oberfläche läuft lokal unter `http://127.0.0.1:8765` und ist nur auf diesem Mac erreichbar.
* Nicht gleichzeitig `bash start.sh` **und** die App handeln lassen – sonst laufen zwei Bots auf demselben Konto.

### Funktionen

| Bereich | Was du damit machst |
|---|---|
| Steuerung | Start · Pause/Weiter · Stop · Kaufen · Verkaufen · **Panik** (pausieren + alle Bot-Positionen schließen) – manuelle Trades und Panik mit Sicherheitsabfrage; vor einem manuellen Trade zeigt die Abfrage das Risiko in € und warnt bei News-Stopp oder Trades gegen den Trend |
| Kurs, Konto, Chart | Bid/Ask mit Spread, 15-Minuten-Chart mit Ein-/Ausstiegen und SL/TP-Linien (umschaltbar auf den Kontoverlauf), Equity groß, heutiger Gewinn/Verlust, Balance, offene Positionen, Trade-Journal mit Trefferquote und Profit-Faktor |
| Schutz | Vorsichtsstufe, Risiko pro Trade in % und €, Trades pro Stunde/Tag gegen das Limit, Tagesverlust gegen das Limit, Verlustserie, „Pause bis …“, Trend M5/M15, letzte Entscheidung des Bots („Signal abgelehnt: gegen M15-Trend“) |
| News | Ampel Normal / Vorsicht / Stopp mit Grund, Gold-Tendenz, nächste wichtige Termine mit Countdown, Schlagzeilen-Stream (FinancialJuice, Trump) mit Link, Status der Quellen |
| Methoden | je Methode Status (Live / Lernt 3/8 / Wartet / Gesperrt / Aus) mit kurzem Grund, Trefferquote und Ø R im Schattenhandel, News-Methoden mit News-Symbol, stärkstes aktuelles Signal gegen den Mindest-Score |
| Einstellungen (**F2**) | Verbindung, Strategie, **Methoden** (jede Methode an/aus, „Bei News handeln“), **Risiko & Geld** (Risiko pro Trade / feste Lots / max. Margin, Auto-Einsatz und dessen Obergrenze, Kapital-Untergrenze, Tagesverlust-Limit in % und €, Tagesziel, Spread-Grenzen), **Vorsicht & Qualität** (Vorsichtsstufe, Einzelwerte oder „Auto (Stufe)“, Trendfilter, Qualitätskontrolle), **News** (Quellen, Sperrzeiten), Positions-Management, App & Mac |
| App & Mac | Bot beim Öffnen starten, automatischer Neustart nach Absturz/Verbindungsverlust, Mac wach halten, **Deckel-Modus**, macOS-Mitteilungen (Trades, Schutz-Pausen, News-Stopps), Töne, Autostart beim Anmelden, Farbschema Schwarz/Weiß |
| Export (**F3**) | alle abgeschlossenen Trades als CSV für Excel/Numbers |
| Hilfe (**F1**) | alle Tasten und Anzeigen kurz erklärt |

Tastenkürzel (in Tooltips und der Hilfe): F1 Hilfe · F2 Einstellungen · F3 CSV · F5 Start · F6 Pause ·
F7 Stop · F8 Kaufen · F9 Verkaufen · F10 Panik · F12 Beenden. Auf dem MacBook die F-Tasten mit
gedrückter `fn`-Taste benutzen – oder einfach ⌥ + Zahl.
Einstellungen werden in `settings.json` im Projektordner gespeichert (nur für dich lesbar).

**Konto wechseln:** **F2 → Verbindung → Handelskonto**: entweder „Aus MetaTrader übernehmen“ (der Bot
nutzt das gerade in MT5 eingeloggte Konto) oder „Fest eingetragenes Konto“ mit Login, Passwort und
Server. Das Passwort wird nur lokal gespeichert und nie wieder angezeigt (leer lassen = behalten).
Hebel und Kontowährung liest der Bot automatisch aus dem verbundenen Konto.

**Einsatz je Trade:** In der Steuerung wählst du vor dem Start 0,5 / 1 / 2 / 3 / 5 % des Kapitals
(so viel kostet ein Stop-Loss höchstens; der Betrag in € steht daneben). Gilt für die laufende
Sitzung, lässt sich auch während des Laufs ändern und springt nach **Stop** automatisch auf 1 % zurück.

### Weiterlaufen bei zugeklapptem Deckel

Normalerweise schläft ein MacBook beim Zuklappen ein – und der Bot mit ihm. Dafür gibt es unter
**F2 → App & Mac** zwei Schalter:

* **Mac wach halten** (Standard: an) – verhindert den Ruhezustand, solange der Bot läuft
  (`caffeinate`). Der Bildschirm darf ausgehen, das gilt aber **nur bei offenem Deckel**.
* **Weiterlaufen bei zugeklapptem Deckel** (Deckel-Modus) – schaltet den Ruhezustand systemweit ab
  (`pmset -a disablesleep 1`). macOS fragt dafür einmal nach deinem **Administrator-Passwort**.
  Solange der Deckel-Modus aktiv ist, steht oben in der Kopfzeile **„Deckel-Modus“** mit Mond-Symbol
  (sonst ein kleines Sonnen-Symbol, solange der Mac wach gehalten wird).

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
**Einstellungen → „Beim Anmelden starten“** und den **Deckel-Modus** ausschalten, über **Menü → App beenden** schließen, dann
die App aus `~/Applications` und das Symbol vom Schreibtisch in den Papierkorb ziehen.

### Ohne App aus dem Terminal

```bash
.venv/bin/python app_server.py   # gleiche Oberfläche, öffnet das Fenster automatisch
bash start.sh                    # klassisches Text-Dashboard (funktioniert weiterhin)
```

## Vorsicht & Qualität (TradeGovernor)

Zwischen Signal und Order prüft `guard.py`, ob ein Trade wirklich passt. Die **Vorsichtsstufe**
(`CAUTION_LEVEL`) liefert die Standardwerte; jedes Feld lässt sich einzeln ändern oder auf
„Auto (Stufe)“ lassen:

| | normal | vorsichtig (Standard) | sehr vorsichtig |
|---|---|---|---|
| Aufschlag Mindest-Signalstärke | 0 | +0,10 | +0,15 |
| Trades pro Stunde / Tag | 4 / 15 | 2 / 8 | 1 / 4 |
| Bestätigungszeit | 2 s | 3 s | 5 s |
| Mindest-Chance/Risiko (Ziel ÷ SL) | 1,2 | 1,5 | 2,0 |
| Pause nach Verlust | 5 min | 15 min | 30 min |
| Pause nach Verlustserie | 3 Verluste → 30 min | 2 → 60 min | 2 → 120 min |
| Schluss für heute | nach 3 Verlusten in Folge | nach 3 | nach 2 |
| Trendfilter | M15 | M15 | M5 + M15 |
| Schatten-Ergebnisse vor Live-Handel | aus | 8 | 12 |

* **Schattenhandel:** Jedes Signal, das die Filter besteht, wird virtuell mit seinem SL/TP
  verfolgt (`logs/shadow.jsonl`, im Simulator `logs/shadow_sim.jsonl`; je Methode die letzten 200
  Ergebnisse, damit seltene News-Methoden nicht verdrängt werden). Ein Modell handelt erst
  echt, wenn genug Ergebnisse vorliegen, der Schnitt der letzten 20 positiv ist und die
  Trefferquote zum Chance/Risiko passt. Vorher zeigt die App „lernt noch (3/8)“ – je nach Markt
  kann das Stunden oder Tage dauern, und es kann auch dabei bleiben, wenn die Signale nichts taugen.
* **Ehrlich:** Bei „sehr vorsichtig“ erreichen Ausbrüche das Chance/Risiko von 2,0 praktisch nie –
  oft ist tagelang kein Trade dabei. Mehr Vorsicht heißt weniger Trades, nicht garantierter Gewinn.
* Trades heute, Verlustserie und Pausen stehen in `logs/guard_state.json` und überstehen Neustarts.
* Manuelle Trades zählen nicht für die Limits; bei News-Stopp läuft ein manueller Trade nur nach
  Rückfrage und mit halbem Risiko.

## Methoden (v3)

Alle Methoden laufen durch denselben TradeGovernor (Mindest-Score, Chance/Risiko, Bestätigungszeit,
Trades pro Stunde/Tag, Verlust-Bremse) und ein **eigenes Schatten-Gate** („lernt noch 3/8“).
Einzeln an/aus: Einstellungen → **Methoden** (bzw. `METHOD_*` in der `.env`). Die Regeln sind feste,
begründete Startwerte – **nicht** auf historische Daten optimiert.

| Methode | Wann | Einstieg | SL / TP |
|---|---|---|---|
| Ausbruch (Breakout) | Tag, mit dem M15-Trend | Kurs bricht mit Schwung aus der Spanne der letzten 30 s | 1–1,3 ATR / 1,5–1,8 ATR |
| Rückkehr (Reversion) | ruhige Phasen, nie gegen klaren M15-Trend | starke Dehnung (Bollinger-Z ≥ 2) und sichtbare Umkehr | Profil-SL / Richtung Mittelwert |
| Pullback | M5- **und** M15-Trend gleich | Rücksetzer bis in die Zone EMA20(M5) ± 0,3 ATR(M5), dann Drehung (imb_fast, mom_z) | hinter dem Rücksetzer-Extrem (≥ 1 ATR) / ≥ MIN_RR × SL |
| Asien-Range-Ausbruch | 07–10 Uhr London | Schlusskurs über/unter der Spanne 00–07 Uhr London (+0,1 ATR), bestätigt durch 2 Schlusskurse oder Retest; max. 1 Trade je Tag und Richtung | Range-Mitte / 1–1,5 × Range-Höhe |
| News-Momentum | 2–20 Min nach wichtigen US-Daten | Ausbruch aus der Spanne der ersten 2 Min **in Richtung der Überraschung** (Ist vs. Prognose aus FinancialJuice) mit mom_z ≥ 1,5 | ≥ 1,5 ATR, hinter der Spannen-Mitte / 2 × SL, halber Einsatz |
| News-Fade | bis 15 Min nach wichtiger Meldung | Bewegung > 2,5 ATR in 3 Min, dann Erschöpfung → Gegenposition; nie gegen News-Tendenz ≥ 0,6 | Extrem + 0,3 ATR / 38–50 % Rücklauf, halber Einsatz |
| Liquiditäts-Sweep (v4) | Tag, nachts halber Einsatz; nie gegen M15 | kurzer Stich (0,05–1,5 ATR) unter Vortags-/Asien-/60-Min-Tief (über Hoch), Schlusskurs zurück, Bestätigungs-Kerze | hinter der Spitze, ≥ 1,5 ATR / ≥ MIN_RR × SL, genug Platz bis zur Gegenseite |
| Squeeze-Ausbruch (v4) | Tag | ≥ 10 von 15 Minuten Bollinger enger als Keltner, Ausbruch aus der Ruhe-Spanne mit mom_z ≥ 1 | Spannen-Mitte / ≥ 1,5 × Spannenhöhe |
| Trend-Dip (v4) | M5 **und** M15 gleich | RSI(2) < 10 (> 90), Bestätigungs-Kerze in Trendrichtung | hinter dem Dip, ≥ 1,5 ATR / ≥ MIN_RR × SL |
| Sitzungs-Mittel (v4) | ruhige Phasen, nie gegen M15 | > 2 Standardabw. vom Durchschnittskurs der Sitzung (TWAP ab 00 UTC / 07 London / 08 NY), Bestätigungs-Kerze | ≥ 1,5 ATR / 80 % des Wegs zum Mittel |
| NY-Eröffnung (v4) | 09:45–11:30 New York | Schlusskurs außerhalb der Spanne 09:30–09:45 NY, mom_z ≥ 0,5; 1× je Tag und Richtung | Spannen-Mitte / ≥ Spannenhöhe |
| Marken-Abpraller (v4) | alle Sitzungen, nie gegen M15 | Kerze mit langem Docht an runder 5-USD-Marke oder Vortags-Pivot (PP/R1/S1), danach Bestätigungs-Kerze | hinter dem Docht, ≥ 1,5 ATR / ≥ MIN_RR × SL |
| Inside-Bar (v4) | Tag, M5 **und** M15 gleich | M5-Kerze innerhalb der vorherigen, Ausbruch in Trendrichtung (bis 10 Min danach) | unter/über der Inside-Bar / ≥ Mutterkerze |
| RSI-Divergenz (v4) | nie gegen M15 | neues Tief/Hoch mit schwächerem RSI(14) (≥ 5 Punkte), Bestätigungs-Kerze | hinter dem Extrem, ≥ 1,5 ATR / ≥ 1,5 ATR |

**Konsens (v4):** Haben mehrere Methoden gleichzeitig ein Signal in dieselbe Richtung, steigt der Score des
besten um 0,04 je zustimmender Methode (max. +0,12); Gegen-Signale senken ihn um 0,06 (max. −0,12).
Die Auslöser-Zeile im Dashboard nennt die zustimmenden Methoden.

**Ursachen-Logik:** Normalmarkt → Ausbruch/Rückkehr/Pullback/Range nach Sitzung. **News-Fenster**
(bis 20 Min nach wichtigen US-Daten, `NEWS_TRADING=true`) → nur die News-Methoden; sie dürfen dann
auch im News-Stopp handeln. **Vor** einem Termin handelt niemand. Schlagzeilen-/Trump-Vorsicht mit
klarer Tendenz → nur Trades in Richtung der Tendenz, halber Einsatz. Nacht (Asien) → nur Rückkehr und
Pullback mit halbem Einsatz. `NEWS_TRADING=false` = altes Verhalten (bei News nur Pause).

Zeitbasis: MT5 liefert Kerzen- und Tickzeiten in der Server-Zeit des Brokers. Der Bot schätzt den
Versatz zur echten UTC-Zeit aus jedem neuen Tick (auf 15 Min gerundet) und rechnet Asien-Range und
News-Fenster in UTC/London-Zeit – wie die Sitzungen. Ehrlich: Die News-Methoden lassen sich nicht
zurücktesten (keine Nachrichten-Historie) und brauchen im Schattenhandel Wochen, bis sie genug
Ergebnisse für den Live-Handel haben. Der Asien-Range-Ausbruch braucht bei breiten Gold-Ranges
(30–70 USD) einen großen Stop – bei 1 % Einsatz und kleinem Konto passt dann oft nicht einmal das
Mindest-Lot (der Bot lässt den Trade dann aus).

## Einsatz bis 100 % und Auto-Einsatz

* **Einsatz je Trade** = so viel Prozent des Eigenkapitals darf ein Stop-Loss kosten (inkl. Spread).
  Wählbar 0,1–100 % je Sitzung im Dashboard (`POST /api/bot/start {"risk_pct": …}` bzw.
  `/api/bot/risk {"pct": …}`), in der `.env` `RISK_PER_TRADE_PCT`. Nach Stop automatisch wieder 1 %.
* **Auto-Einsatz** (`AUTO_RISK=true`, Obergrenze `AUTO_RISK_MAX_PCT`, Standard 5 %): Hat eine Methode
  im Schatten-Gate mindestens max(SHADOW_MIN_SAMPLES, 10) Ergebnisse und besteht es, rechnet der Bot
  **halbes Kelly** aus den letzten 30 Ergebnissen: p = Trefferquote (Laplace-geglättet), b = Ø Gewinn-R ÷
  Ø Verlust-R, f\* = p − (1 − p)/b, Einsatz = f\*/2 (Beispiel p = 0,6, b = 1,5 → 16,7 %), skaliert mit
  der Signalstärke (voll ab Mindest-Score + 0,2). Nie unter deinem Einsatz, nie über
  max(deinem Einsatz, Obergrenze). Ohne Nachweis bleibt es bei deinem Einsatz. Grund steht im Log und im
  Schutz-Panel, z. B. „Einsatz 3,2 % (Kelly ½ aus 18 Schatten-Trades, 61 % Treffer)“.
* Danach wirken der News-Faktor (Vorsicht × 0,5; im Stopp-Fenster nach einer Veröffentlichung, wo nur
  News-Methoden handeln dürfen, ebenfalls × 0,5) und der Methoden-Faktor (News-Methoden, Nacht: × 0,5) –
  ein News-Trade im Stopp-Fenster also mit einem Viertel des Einsatzes, ohne Stopp mit der Hälfte. Dann wie
  bisher Margin-Deckel (`MARGIN_USAGE`), Kapital-Untergrenze (`EQUITY_STOP`) und Mindest-Lot (nie
  aufrunden). Das Schutz-Panel zeigt, wenn die Margin den Einsatz begrenzt („Bei Hebel 1:100 begrenzt
  die Margin den Einsatz auf ca. 6 %“).
* ⚠️ **Ehrlich:** Über 10 % kann ein einziger Stop-Loss einen großen Teil des Kontos kosten; bei 50 %
  reichen zwei Verluste. Schatten-Ergebnisse sind Vergangenheit – „Sicherheit“ heißt hier nur
  „hat zuletzt im Schattenhandel funktioniert“, nie Garantie.

## News

`news.py` fragt drei **inoffizielle** Quellen ab (Ausfälle legen den Bot nie lahm; die letzten
Daten bleiben in `logs/news_cache.json`):

| Quelle | Abruf | Wirkung |
|---|---|---|
| Wirtschaftskalender (ForexFactory-Export, `nfs.faireconomy.media`) | alle 15 min | wichtiger US-Termin: **Stopp** je nach Bedeutung – CPI/NFP/Fed-Zins 15 min vorher bis 30 min danach, PCE/BIP/Einzelhandel/ISM … 10/15 min, übrige 5/10 min; Bot-Positionen 2 min vorher schließen (nicht bei den übrigen); mittlerer Termin: Vorsicht ±10 min |
| FinancialJuice-Schlagzeilen (RSS) | jede Minute | wichtige Schlagzeile < 10 min: Vorsicht; **Stopp je nach Schwere** (2–60 min, siehe unten); mehrere wichtige kurz hintereinander: Stopp 2 min (ab 4 Meldungen 3 min) |
| Trump-Posts (`trumpstruth.org`, Archiv-Spiegel von Truth Social) | alle 2 min | Post < 20 min: Vorsicht; mit Markt-Stichwort (Zölle, Fed, China, Gold, Dollar, Krieg, Iran, Russland, Öl, Sanktionen): kurzer Stopp je nach Inhalt (meist 2–7 min) |

**Schweregrad einer Schlagzeile** (`news.headline_severity`): Grundwert nach Art der Meldung (Atomwaffen 9,
Kriegserklärung/Bündnisfall 8, Invasion 6,5, Fed-Notfall/US-Zahlungsausfall 6, Krieg 4,5, Angriff/Rakete 3,
Drohne/Explosion 2,5, Eilmeldung 2), Zuschlag für die Beteiligten (zwei Großmächte gegeneinander +3,
Großmacht gegen Regionalmacht +1,5, laufende Konflikte wie Russland–Ukraine −1), für Verschärfung
(massiv, Vergeltung, Mobilmachung …) und wenn weitere Meldungen nachkommen; Abschläge für Nebenziele
(Tanker, Schiff, Pipeline), kleine Akteure (Huthi, Miliz), „abgefangen/keine Opfer“, bloße Drohungen und
Entspannung. Pause = 2 × 1,5^(Schwere − 2) Minuten (Schwere 2 → 2 min, 4 → 5, 6 → 10, 8 → 23, 10 → 51).

* **Vorsicht** = halbes Risiko, strengere Signale, keine Trades gegen eine deutliche Gold-Tendenz.
  **Stopp** = keine neuen Einstiege.
* Die Einstufung der Schlagzeilen (wichtig? gut oder schlecht für Gold?) ist eine **grobe
  Stichwort-Heuristik**: Verneinungen („no rate cut“) und Zusammenhänge versteht sie nicht. Sie soll
  den Bot nur vorsichtiger machen, sie sagt keine Kurse voraus. Der Trump-Spiegel kann Minuten bis
  Stunden hinterherhinken; FinancialJuice meldet Truth-Social-Posts oft schneller.
* Abrufe senden den User-Agent `GoldScalper/2.0 (+demo bot)`, mindestens 60 s Abstand je Quelle,
  bei Fehlern wird bis 10 min gewartet. Ausschalten: Einstellungen → News oder `NEWS_ENABLED=false`.
* Am Wochenende gibt es oft noch keinen Kalender der Folgewoche – dann ist die Terminliste leer.

## Lernen aus Erfahrung

`learner.py` (Einstellungen → **Lernen**, `LEARNING_ENABLED` / `LEARNING_SLTP`):

* **Erfahrungen sammeln:** Jedes bestätigte Signal (dieselben wie im Schattenhandel, max. 1 offenes je
  Methode) wird Tick für Tick bis zum Ende verfolgt – mit dem Original-SL/TP und 20 Varianten (Stop
  0,75–1,5×, Ziel 0,75–2×), verwaltet wie live (Einstand, Trailing, Zeit-Stopp), gerechnet in
  „Budget-R“ inkl. Spread und Schlupf. Gespeichert in `logs/learner.json` (Simulator: `logs/learner_sim.json`).
* **Lagen:** Je Methode und Lage (Sitzung, mit/gegen M15-Trend, Schwankung, Spread-Anteil) eine vorsichtige
  Statistik (neuere Erfahrungen zählen mehr). Erst wenn eine Methode in einer Lage über **mind. 20 Signale
  an mind. 5 Tagen** eindeutig verliert (strenge Statistik-Hürde, Vergleich mit dem Rest), wird sie dort
  live **gesperrt** bzw. nur mit **halbem Einsatz** gehandelt; im Schatten läuft sie weiter, damit die
  Sperre wieder fallen kann. Verliert eine Methode insgesamt klar → halber Einsatz (nie Sperre).
* **Stop/Ziel:** Nur weitere Stops (1–1,5×) mit mindestens genauso viel weiterem Ziel – Chance/Risiko und
  Spread-Anteil werden nie schlechter. Übernommen erst nach mind. 60 Signalen an 8 Tagen mit klarem
  Vorteil und einer anschließenden Probe über 20 Signale; schnelle Rückkehr, wenn es nicht mehr passt.
  Nur bei Positionsgröße „Risiko pro Trade“ (dann bleibt der Geld-Einsatz gleich).
* **Treffer-Modell:** Eine kleine logistische Regression schätzt die Gewinnchance. Sie wirkt erst nach
  300 bewerteten Vorhersagen und nur, wenn sie nachweislich besser ist als die einfache Trefferquote –
  und dann nur, um schwache Signale auszusortieren.
* **Grenzen:** Gelerntes macht den Bot nur vorsichtiger (Sperre, halber Einsatz, weiterer Stop); es
  schaltet keine Methode ein, handelt nie im News-Stopp und erhöht nie den Einsatz. Positives wird nur
  angezeigt. Fehler im Lernmodul stoppen nie den Handel (nach 20 Fehlern pausiert das Lernen).
  „Zurücksetzen“ in der Lernen-Karte löscht das Gelernte.
* **Ehrlich:** Die Hürden sind so gewählt, dass sie bei reinem Zufall fast nie anschlagen (simuliert:
  ca. 0,7 % fälschlich gesperrte gute Signale). Dafür braucht Lernen **Wochen** an Daten. Im 5-Tage-Rücktest
  sammelt der Bot 332 Erfahrungen, nimmt aber noch keine Anpassung vor – Ergebnis identisch mit „ohne
  Lernen“. Lernen macht aus einer Methode ohne Vorteil keine Gewinnmaschine; es schützt vor dem, was
  nachweislich nicht funktioniert.

### KI-Analyse (optional, Claude)

Einstellungen → **KI-Analyse**: einschalten und einen API-Schlüssel von console.anthropic.com eintragen
(kostenpflichtig, je Analyse wenige Cent). Einmal täglich nach Handelsschluss (ca. 23 Uhr) und auf
Knopfdruck („KI-Analyse“ in der Lernen-Karte) bekommt Claude die Statistiken der letzten Tage und das
Gelernte (keine Kontonummer, keine Zugangsdaten) und schreibt eine kurze Auswertung auf Deutsch: was gut
und schlecht lief, was der Bot schon selbst angepasst hat und welche Einstellungen du ändern könntest.
Die KI ändert selbst nichts am Bot. Die tägliche Analyse kommt auch per Telegram.

## Telegram

Der Bot schickt dir auf Wunsch Nachrichten aufs Handy (nur senden – über Telegram kann niemand den Bot
steuern):

* jeder geschlossene Trade: `🟢 +12,40 € · KAUF Trend-Dip` mit Lot, Ein-/Ausstieg, Grund, Dauer und
  „Heute: … · Konto …“ (optional auch jeder eröffnete Trade mit Auslöser)
* am Ende jeder Handelszone (Asien, Europa/London, USA/New York): Ergebnis, Trefferquote, bester und
  schlechtester Trade, Ergebnis je Methode
* Tagesbericht nach Handelsschluss in New York (ca. 22:45 Uhr) mit Aufteilung nach Zonen – verpasste
  Berichte (Mac war aus) werden beim nächsten Start nachgereicht
* wichtige Warnungen (Bot gestoppt, Kapitalgrenze, „Schluss für heute“)

Einrichtung: In Telegram **@BotFather** öffnen → `/newbot` → Namen wählen → den Token in der App unter
Einstellungen → **Telegram** eintragen, „Telegram-Nachrichten“ einschalten, speichern. Danach deinem neuen
Bot einmal „Hallo“ schreiben – die App erkennt den Chat automatisch und antwortet mit „Verbunden“.
Der Token wird nur lokal in `settings.json` gespeichert (nur für dich lesbar) und nie angezeigt.

## Rücktest (alt vs. neu)

```bash
.venv/bin/python backtest.py --fetch --compare      # lädt Gold-Minutenkerzen (Yahoo GC=F) der letzten Tage
.venv/bin/python backtest.py --data gc_1m.json --compare --trades
```

Vergleicht die alten Einstellungen (max. Margin) mit den Vorsichtsstufen von v2 (nur Ausbruch/Rückkehr)
und v3 (alle Methoden, Auto-Einsatz) sowie Pullback und Asien-Range-Ausbruch einzeln – mit denselben
Modellen und demselben Governor wie live. Grenzen: Futures- statt Broker-Kurs, künstliche Ticks, fester
Spread, News und die News-Methoden sind nicht rücktestbar, sehr kleine Stichprobe.

**v4 (gleiche 5 Tage):** alle 12 rücktestbaren Methoden + Konsens: 31 Trades, 39 % Treffer, Ø −0,36 R,
Endstand 1.425 € (v3: 1.383 €). Einzeln: Sitzungs-Mittel 7 Trades/71 % Treffer/±0 R, NY-Eröffnung
4 Trades/75 %/+0,13 R, Trend-Dip 16 Trades/50 %/−0,13 R, Liquiditäts-Sweep 25/36 %/−0,36 R,
Marken-Abpraller 15/33 %/−0,49 R, RSI-Divergenz 18/50 %/−0,36 R, Squeeze 0 Trades, Inside-Bar 1 Trade.
Etwas besser als v3, aber weiterhin **kein nachgewiesener Vorteil** – die Stichproben sind winzig.
Umkehr-Methoden haben einen Mindest-Stop von 1,5 ATR und warten auf eine Bestätigungs-Kerze, weil Gold
in 15 Minuten im Schnitt > 2 ATR gegen den Einstieg schwankt.

Ergebnis v3 auf 5 Tagen Gold-Minutenkerzen (05.–09.10.2026, 1.500 € Start), ehrlich: **keine Methode zeigt
einen Vorteil.** v3 „normal“ (31 Trades, Ø −0,43 R, Endstand 1.383 €) liegt praktisch gleichauf mit v2
„normal“ (29 Trades, 1.366 €); Pullback allein verliert (18 Trades, 28 % Treffer, Ø −0,63 R). Der
Asien-Range-Ausbruch hatte nur 2 bestätigte Setups – bei Ranges von 37–73 USD passte bei 1 % Einsatz nicht
einmal das Mindest-Lot. „Vorsichtig“ und „sehr vorsichtig“ handeln gar nicht, weil kein Modell im
Schattenhandel positiv war; der Auto-Einsatz hat folgerichtig nie erhöht. Der Schutz wirkt (Verlust
≈ 8 % statt Totalverlust wie mit „max“), eine Gewinnstrategie ist das nicht.

## Dateien

| Datei | Zweck |
|---|---|
| `config.py` | Lädt und validiert Parameter aus `.env` |
| `.env.example` | Vorlage für Zugangsdaten, Positionsgröße, Vorsicht, News, SL/TP, Strategie |
| `guard.py` | TradeGovernor: Vorsichtsstufen, Limits, Verlust-Bremse, Trendfilter, Schattenhandel, Risiko-Lot |
| `news.py` | News-Monitor: Kalender, FinancialJuice, Trump-Posts, Bewertung NORMAL/VORSICHT/STOPP, Schweregrad → Pausen-Minuten |
| `tg_notify.py` | Telegram-Nachrichten: +/− je Trade, Bericht je Handelszone, Tagesbericht, Warnungen |
| `learner.py` | Lernen aus Erfahrung: Lage-Statistik, Treffer-Modell, SL/TP-Varianten (v5) |
| `ai_coach.py` | Optionale KI-Analyse mit Claude (eigener API-Schlüssel) (v5) |
| `backtest.py` | Rücktest alt vs. neu auf echten Gold-Minutenkerzen |
| `mt5_bridge.py` | MT5-Schnittstelle: native API, mt5linux, eigene Socket-Brücke, Simulator |
| `strategy.py` | Tick-Loop, Breakout-Detektor (O(1)), Bracket-Ausführung, Trailing, Statistik |
| `logger.py` | rich-Logger mit ms-Timestamps + Datei-Log |
| `main.py` | Einstieg, Live-Dashboard, sauberer Shutdown (Strg+C / SIGTERM) |
| `app_server.py` | Desktop-App: lokaler Server (nur 127.0.0.1) für die Oberfläche |
| `bot_runtime.py` | Desktop-App: startet/überwacht Brücke + Bot, liefert Live-Daten |
| `settings.py` | Desktop-App: Einstellungen (`settings.json`) inkl. einmaliger Umstellung alter Dateien |
| `macos.py` | Mac-Helfer: Mitteilungen, Wachhalten, Deckel-Modus, Autostart, App-Fenster |
| `web/` | Oberfläche (HTML/CSS/JS, ohne externe Bibliotheken) |
| `install_app.sh` | Baut „Gold Scalper.app“ + Schreibtisch-Symbol (`--entfernen` zum Deinstallieren) |
| `make_icon.py` | Zeichnet das App-Symbol (reines Python) |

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
  EMA 15 s / 90 s, Spread-Mittel und -Z-Score. Beim Start werden 1.500 M1-Kerzen aus MT5 geladen
  (daraus auch die M5-/M15-Trends für den Trendfilter).
* **Modelle** (`signals.py`): Breakout/Momentum und Mean-Reversion liefern Scores 0..1, das
  Sitzungsprofil (`regime.py`) gewichtet sie; gehandelt wird nur das stärkste Signal über der
  Mindest-Signalstärke.
* **Spread**: entscheidend ist Spread ÷ Kursziel (hoher Nacht-Spread ist ok, wenn die Volatilität
  passt); kurzfristige Spread-Spitzen werden übersprungen; `MAX_SPREAD_POINTS` ist nur die harte Obergrenze.
* **Risiko**: SL/TP aus ATR, Einstand ab x·R, ATR-Trailing, Zeit-Stopp für stagnierende Trades.
  Lot-Größe standardmäßig nach Risiko (`LOT_SIZE=risk`, `RISK_PER_TRADE_PCT=1`): ein Stop-Loss
  kostet höchstens 1 % des Eigenkapitals; passt nicht einmal das kleinste Lot, wird nicht gehandelt.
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
asyncio-Loop blockiert nie. `TICK_POLL_INTERVAL_MS` steuert die Polling-Frequenz (Standard 2 ms; in der App unter Einstellungen → App & Mac änderbar).
