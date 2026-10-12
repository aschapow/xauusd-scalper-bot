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

## Neu in Version 3 – mehr Methoden, Einsatz bis 100 %

* **Sechs Handelsmethoden**, ausgewählt nach Ursache (Tageszeit, Nachrichtenlage, Veröffentlichung):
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
| Wirtschaftskalender (ForexFactory-Export, `nfs.faireconomy.media`) | alle 15 min | wichtiger US-Termin: **Stopp** 15 min vorher bis 30 min danach, Bot-Positionen 2 min vorher schließen; mittlerer Termin: Vorsicht ±10 min |
| FinancialJuice-Schlagzeilen (RSS) | jede Minute | wichtige Schlagzeile < 10 min: Vorsicht; Eilmeldung/Krieg/Angriff oder mehrere wichtige kurz hintereinander: Stopp 15 min |
| Trump-Posts (`trumpstruth.org`, Archiv-Spiegel von Truth Social) | alle 2 min | Post < 20 min: Vorsicht; mit Markt-Stichwort (Zölle, Fed, China, Gold, Dollar, Krieg, Iran, Russland, Öl, Sanktionen): Stopp 20 min |

* **Vorsicht** = halbes Risiko, strengere Signale, keine Trades gegen eine deutliche Gold-Tendenz.
  **Stopp** = keine neuen Einstiege.
* Die Einstufung der Schlagzeilen (wichtig? gut oder schlecht für Gold?) ist eine **grobe
  Stichwort-Heuristik**: Verneinungen („no rate cut“) und Zusammenhänge versteht sie nicht. Sie soll
  den Bot nur vorsichtiger machen, sie sagt keine Kurse voraus. Der Trump-Spiegel kann Minuten bis
  Stunden hinterherhinken; FinancialJuice meldet Truth-Social-Posts oft schneller.
* Abrufe senden den User-Agent `GoldScalper/2.0 (+demo bot)`, mindestens 60 s Abstand je Quelle,
  bei Fehlern wird bis 10 min gewartet. Ausschalten: Einstellungen → News oder `NEWS_ENABLED=false`.
* Am Wochenende gibt es oft noch keinen Kalender der Folgewoche – dann ist die Terminliste leer.

## Rücktest (alt vs. neu)

```bash
.venv/bin/python backtest.py --fetch --compare      # lädt Gold-Minutenkerzen (Yahoo GC=F) der letzten Tage
.venv/bin/python backtest.py --data gc_1m.json --compare --trades
```

Vergleicht die alten Einstellungen (max. Margin) mit den Vorsichtsstufen von v2 (nur Ausbruch/Rückkehr)
und v3 (alle Methoden, Auto-Einsatz) sowie Pullback und Asien-Range-Ausbruch einzeln – mit denselben
Modellen und demselben Governor wie live. Grenzen: Futures- statt Broker-Kurs, künstliche Ticks, fester
Spread, News und die News-Methoden sind nicht rücktestbar, sehr kleine Stichprobe.

Ergebnis auf 5 Tagen Gold-Minutenkerzen (05.–09.10.2026, 1.500 € Start), ehrlich: **keine Methode zeigt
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
| `news.py` | News-Monitor: Kalender, FinancialJuice, Trump-Posts, Bewertung NORMAL/VORSICHT/STOPP |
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
