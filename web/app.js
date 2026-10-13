/* ═══════════════════════════════════════════════════════════════════════
   GOLD SCALPER – Oberfläche (modernes Dashboard)
   Reines JavaScript, keine Bibliotheken. Spricht mit app_server.py über
   REST (POST mit Header X-Token) und WebSocket (/ws?token=…).
   Leistung: keine Dauer-Animationen; das Chart wird nur neu gezeichnet, wenn
   sich seine Daten ändern, und gar nicht, solange das Fenster verborgen ist.
   ═══════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  /* ───────────────────────── Token ───────────────────────── */
  var PLACEHOLDER = '__TO' + 'KEN__';

  function validToken(t) {
    return typeof t === 'string' && t.length >= 8 && t !== PLACEHOLDER && /^[A-Za-z0-9_\-.~+\/=]+$/.test(t);
  }
  function parseToken(text) {
    if (!text) return '';
    var m = /window\.([A-Za-z0-9_\-$]+)\s*=\s*["']([^"']*)["']/.exec(text);
    if (m) {
      if (validToken(m[2])) return m[2];
      if (validToken(m[1])) return m[1];
    }
    var q = /["']([^"']+)["']/.exec(text);
    return q && validToken(q[1]) ? q[1] : '';
  }
  function readToken() {
    if (validToken(window.__TOKEN__)) return window.__TOKEN__;
    var el = document.getElementById('gs-token');
    return parseToken(el ? el.textContent : '');
  }
  var TOKEN = readToken();
  window.__TOKEN__ = TOKEN;

  async function refreshToken() {
    try {
      var r = await fetch('/', { cache: 'no-store', credentials: 'same-origin' });
      if (!r.ok) return false;
      var html = await r.text();
      var m = /<script[^>]*id=["']gs-token["'][^>]*>([\s\S]*?)<\/script>/i.exec(html);
      var t = parseToken(m ? m[1] : '');
      if (!t) {
        var m2 = /window\.__TOKEN__\s*=\s*["']([^"']+)["']/.exec(html);
        t = m2 && validToken(m2[1]) ? m2[1] : '';
      }
      if (t && t !== TOKEN) { TOKEN = t; window.__TOKEN__ = t; return true; }
    } catch (e) { /* Server (noch) nicht erreichbar */ }
    return false;
  }

  /* ───────────────────────── Hilfsfunktionen ───────────────────────── */
  function $(id) { return document.getElementById(id); }
  function isNum(v) { return typeof v === 'number' && isFinite(v); }
  function toNum(v) {
    if (isNum(v)) return v;
    if (typeof v === 'string' && v.trim() !== '') {
      var n = Number(v.trim().replace(/\s/g, '').replace(',', '.'));
      return isFinite(n) ? n : null;
    }
    return null;
  }
  /* Zahl aus einem Eingabefeld, deutsch gelesen: „1.000“ / „1.000,50“ = Tausenderpunkt,
     „2,5“ oder „2.5“ = Dezimalzahl. Uneindeutiges („1,250.5“, „1.2.3“) → null (= ungültig). */
  function parseInputNum(raw) {
    var t = String(raw == null ? '' : raw).trim().replace(/[\s  ']/g, '');
    if (t === '') return null;
    if (/^[-+]?[1-9]\d{0,2}(\.\d{3})+(,\d*)?$/.test(t)) t = t.replace(/\./g, '').replace(',', '.');
    else if (t.indexOf(',') >= 0) {
      if (t.indexOf('.') >= 0 || t.indexOf(',') !== t.lastIndexOf(',')) return null;
      t = t.replace(',', '.');
    }
    if (!/^[-+]?(\d+\.?\d*|\.\d+)$/.test(t)) return null;
    var n = Number(t);
    return isFinite(n) ? n : null;
  }
  function toBool(v) {
    if (typeof v === 'boolean') return v;
    if (typeof v === 'number') return v !== 0;
    if (typeof v === 'string') return /^(1|true|yes|y|on|ja|an)$/i.test(v.trim());
    return false;
  }
  function arr(v) { return Array.isArray(v) ? v : []; }
  function obj(v) { return v && typeof v === 'object' && !Array.isArray(v) ? v : {}; }
  function objOrNull(v) { return v && typeof v === 'object' && !Array.isArray(v) ? v : null; }
  function str(v) { return v == null ? '' : String(v); }
  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function clone(v) { return v === undefined ? undefined : JSON.parse(JSON.stringify(v)); }
  function same(a, b) { return JSON.stringify(a) === JSON.stringify(b); }
  function setText(el, txt) {
    if (typeof el === 'string') el = $(el);
    if (!el) return;
    txt = txt == null ? '' : String(txt);
    if (el.textContent !== txt) el.textContent = txt;
  }
  function setHTML(el, html) {
    if (typeof el === 'string') el = $(el);
    if (!el) return;
    if (el._html !== html) { el.innerHTML = html; el._html = html; }
  }
  function setCls(el, cls) {
    if (typeof el === 'string') el = $(el);
    if (el && el.className !== cls) el.className = cls;
  }
  function toggle(el, cls, on) {
    if (typeof el === 'string') el = $(el);
    if (el) el.classList.toggle(cls, !!on);
  }
  function show(el, on) {
    if (typeof el === 'string') el = $(el);
    if (el && el.hidden === !!on) el.hidden = !on;
  }
  function signCls(el, v) {
    if (typeof el === 'string') el = $(el);
    if (!el) return;
    v = toNum(v);
    el.classList.toggle('up', v !== null && v > 0.0000001);
    el.classList.toggle('down', v !== null && v < -0.0000001);
  }
  function mk(tag, cls, html) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (html != null) e.innerHTML = html;
    return e;
  }
  function icon(name, cls) { return '<svg class="ic' + (cls ? ' ' + cls : '') + '" aria-hidden="true"><use href="#i-' + name + '"/></svg>'; }

  /* Zahlen deutsch formatiert */
  var NF = {};
  function nf(d) {
    var k = 'g' + d;
    return NF[k] || (NF[k] = new Intl.NumberFormat('de-DE', { minimumFractionDigits: d, maximumFractionDigits: d }));
  }
  function nfPlain(d) {
    var k = 'p' + d;
    return NF[k] || (NF[k] = new Intl.NumberFormat('de-DE', { minimumFractionDigits: d, maximumFractionDigits: d, useGrouping: false }));
  }
  function fmt(v, d, dash) {
    v = toNum(v);
    if (v === null) return dash == null ? '—' : dash;
    return nf(d == null ? 2 : d).format(v);
  }
  function fmtSigned(v, d) {
    v = toNum(v);
    if (v === null) return '—';
    d = d == null ? 2 : d;
    var r = Number(v.toFixed(d));
    var s = nf(d).format(Math.abs(r));
    return (r > 0 ? '+' : r < 0 ? '−' : '±') + s;
  }
  function pad2(n) { return (n < 10 ? '0' : '') + n; }
  function fmtDur(sec) {
    sec = toNum(sec);
    if (sec === null || sec < 0) return '—';
    sec = Math.floor(sec);
    var h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
    return h ? h + ':' + pad2(m) + ':' + pad2(s) : m + ':' + pad2(s);
  }
  function parseTime(iso) {
    if (iso == null || iso === '') return null;
    var d = isNum(iso) ? new Date(iso > 1e12 ? iso : iso * 1000) : new Date(iso);
    return isNaN(d.getTime()) ? null : d;
  }
  var WD = ['So', 'Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa'];
  function fmtClock(iso, withSec) {
    var d = parseTime(iso);
    if (!d) return typeof iso === 'string' ? iso.slice(11, 19) || '—' : '—';
    var t = pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + (withSec ? ':' + pad2(d.getSeconds()) : '');
    var now = new Date();
    if (d.toDateString() !== now.toDateString()) t = pad2(d.getDate()) + '.' + pad2(d.getMonth() + 1) + '. ' + t;
    return t;
  }
  /* Uhrzeit für Termine: heute „14:30“, sonst „Mo 14:30“ */
  function fmtWhen(d) {
    if (!d) return '—';
    var t = pad2(d.getHours()) + ':' + pad2(d.getMinutes());
    return d.toDateString() === new Date().toDateString() ? t : WD[d.getDay()] + ' ' + t;
  }
  function minutesText(m) {
    if (m < 60) return m + ' Min';
    if (m < 1440) { var h = Math.floor(m / 60), r = m % 60; return h + ' Std' + (r ? ' ' + r + ' Min' : ''); }
    var dd = Math.floor(m / 1440), hh = Math.floor(m % 1440 / 60);
    return dd + ' T' + (hh ? ' ' + hh + ' Std' : '');
  }
  /* Countdown bis zu einem Zeitpunkt (Sekunden): „in 12 Min“ / „vor 5 Min“ */
  function fmtIn(sec) {
    if (sec >= 0) return sec < 60 ? 'in < 1 Min' : 'in ' + minutesText(Math.ceil(sec / 60 - 1e-9));
    var m = Math.floor(-sec / 60 + 1e-9);
    return m < 1 ? 'jetzt' : 'vor ' + minutesText(m);
  }
  function fmtLeft(sec) {
    if (sec <= 0) return 'gleich vorbei';
    return sec < 60 ? 'noch < 1 Min' : 'noch ' + minutesText(Math.ceil(sec / 60 - 1e-9));
  }
  function fmtSymbol(sym) {
    if (!sym || typeof sym !== 'string') return 'XAU/USD';
    var m = /^([A-Z]{3})([A-Z]{3})(.*)$/.exec(sym.toUpperCase());
    return m ? m[1] + '/' + m[2] + m[3] : sym.toUpperCase();
  }
  function safeLink(u) {
    u = str(u).trim();
    return /^https?:\/\/[^\s"'<>]+$/i.test(u) ? u : '';
  }

  /* ───────────────────────── Zustand ───────────────────────── */
  var S = {
    snap: null,
    hist: { prices: [], equity: [], markers: [] },
    histSig: '',
    histVer: 0,
    schema: [],
    groups: [],
    settings: { env: {}, app: {} },
    connected: false,
    everConnected: false,
    quitting: false,
    preview: null,          // Live-Vorschau aus den Einstellungen (theme/sounds)
    lastState: 0,
    busy: {},
    seenClosed: null,
    noticeAcked: '',
    chartMode: 'price',
    evAll: false
  };
  function snap() { return S.snap || {}; }
  function digits() {
    var d = toNum(snap().digits);
    return d === null ? 2 : clamp(Math.round(d), 0, 6);
  }
  /* Kontowährung: zuletzt bekannte Währung merken; ohne Konto keine erfundene Währung anzeigen */
  var lastCurrency = '';
  function currency() {
    var a = snap().account;
    if (a && a.currency) lastCurrency = String(a.currency);
    else if (snap().guard && snap().guard.currency) lastCurrency = String(snap().guard.currency);
    else if (!lastCurrency) { var c0 = arr(snap().closed)[0]; if (c0 && c0.currency) lastCurrency = String(c0.currency); }
    return lastCurrency;
  }
  function curSfx() { var c = currency(); return c ? ' ' + (c === 'EUR' ? '€' : c === 'USD' ? '$' : c) : ''; }
  function botPositions() { return arr(snap().positions).filter(function (p) { return p && p.bot !== false; }); }
  function env() { return obj(S.settings.env); }

  var STATUS = {
    RUNNING: ['Läuft', 'st-run'],
    PAUSED: ['Pausiert', 'st-pause'],
    STARTING: ['Startet …', 'st-wait'],
    STOPPED: ['Gestoppt', 'st-off'],
    HALTED: ['Angehalten', 'st-err'],
    ERROR: ['Fehler', 'st-err']
  };
  var BACKENDS = { socket: 'MT5-Brücke', sim: 'Simulator', auto: 'Automatisch', native: 'MT5', mt5linux: 'MT5 (Linux)' };
  var STRATS = { adaptive: 'Adaptiv', breakout: 'Klassisch' };
  var REGIMES = { TREND: 'Trend', RANGE: 'Seitwärts', NEUTRAL: 'Neutral' };
  var CAUTION = { normal: 'Normal', vorsichtig: 'Vorsichtig', sehr_vorsichtig: 'Sehr vorsichtig' };
  var LEVELS = { NORMAL: ['Normal', 'lv-normal'], VORSICHT: ['Vorsicht', 'lv-vorsicht'], STOPP: ['Stopp', 'lv-stopp'] };
  var HIDDEN_FIELDS = ['crt_effects'];
  /* Kurzbeschreibung unter der Gruppen-Überschrift in den Einstellungen */
  var GROUP_SUB = {
    'Methoden': 'Welche Handelsmethoden der Bot verwenden darf. Jede Methode handelt erst live, wenn sie sich im Schattenhandel (ohne Geld) bewährt hat – welche gerade aktiv ist, zeigt das Feld „Methoden“ im Dashboard.',
    'Lernen': 'Der Bot wertet jedes Signal im Hintergrund aus. Gelerntes macht ihn nur wählerischer – er erhöht dadurch nie den Einsatz. Was er gelernt hat, zeigt die Karte „Lernen“ im Dashboard.',
    'KI-Analyse': 'Optional: Claude (KI von Anthropic) liest deine Trade-Statistik und schreibt dir Hinweise auf Deutsch. Die KI ändert nichts am Bot. Kostenpflichtig über deinen eigenen Schlüssel, je Analyse meist wenige Cent.'
  };
  /* Prozent-Einstellungen, bei denen ab einem Wert ein Warnhinweis erscheint (Schema kann warn_above selbst setzen) */
  var WARN_ABOVE = { RISK_PER_TRADE_PCT: 10, AUTO_RISK_MAX_PCT: 10 };
  /* Standardwerte je Vorsichtsstufe (Spezifikation): [Trades/Std., Trades/Tag, Verluste bis Pause] – nur Anzeige ohne laufenden Bot */
  var CAUTION_DEFAULTS = { normal: [4, 15, 3], vorsichtig: [2, 8, 2], sehr_vorsichtig: [1, 4, 2] };
  /* Werte, die „Auto (Stufe)“ je Vorsichtsstufe bedeutet [normal, vorsichtig, sehr_vorsichtig] – nur als Anzeige-Hilfe */
  var LEVEL_DEFAULTS = {
    MIN_SCORE_BONUS: [0, 0.10, 0.15], MAX_TRADES_PER_HOUR: [4, 2, 1], MAX_TRADES_PER_DAY: [15, 8, 4], CONFIRM_SEC: [2, 3, 5],
    MIN_RR: [1.2, 1.5, 2.0], COOLDOWN_AFTER_LOSS_MIN: [5, 15, 30], LOSS_STREAK_PAUSE: [3, 2, 2], LOSS_PAUSE_MIN: [30, 60, 120]
  };
  var LEVEL_IDX = { normal: 0, vorsichtig: 1, sehr_vorsichtig: 2 };   // aus v1, wirkt im neuen Design nicht mehr

  /* ───────────────────────── Töne (WebAudio, leise Sinus-Töne) ───────────────────────── */
  var Sound = {
    ctx: null, master: null, enabled: true, muted: false,
    unlock: function () {
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      try {
        if (!this.ctx) {
          this.ctx = new AC();
          this.master = this.ctx.createGain();
          this.master.gain.value = 0.09;
          this.master.connect(this.ctx.destination);
        }
        if (this.ctx.state === 'suspended') this.ctx.resume().catch(function () {});
      } catch (e) { this.ctx = null; }
    },
    tone: function (f, at, dur, vol, slide) {
      var c = this.ctx, t0 = c.currentTime + at;
      var o = c.createOscillator(), g = c.createGain();
      o.type = 'sine';
      o.frequency.setValueAtTime(f, t0);
      if (slide) o.frequency.exponentialRampToValueAtTime(slide, t0 + dur);
      g.gain.setValueAtTime(0.0001, t0);
      g.gain.exponentialRampToValueAtTime(vol || 1, t0 + 0.012);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
      o.connect(g); g.connect(this.master);
      o.start(t0); o.stop(t0 + dur + 0.03);
    },
    play: function (name) {
      if (!this.enabled || this.muted || !this.ctx || this.ctx.state !== 'running') return;
      var self = this;
      try {
        switch (name) {
          case 'open': self.tone(660, 0, 0.12, 0.8); self.tone(880, 0.1, 0.16, 0.8); break;
          case 'win': [587, 740, 880].forEach(function (f, i) { self.tone(f, i * 0.09, i === 2 ? 0.28 : 0.12, 0.8); }); break;
          case 'loss': self.tone(392, 0, 0.32, 0.9, 262); break;
          case 'alarm': for (var i = 0; i < 4; i++) self.tone(i % 2 ? 660 : 880, i * 0.18, 0.15, 0.9); break;
          case 'info': self.tone(988, 0, 0.1, 0.5); break;
          case 'error': self.tone(330, 0, 0.12, 0.8); self.tone(247, 0.13, 0.2, 0.8); break;
          default: break;   /* 'click' bewusst stumm – dezente Oberfläche */
        }
      } catch (e) { /* Audio ist optional */ }
    }
  };
  function unlockAudio() { Sound.unlock(); }
  window.addEventListener('pointerdown', unlockAudio, true);
  window.addEventListener('keydown', unlockAudio, true);

  /* ───────────────────────── Darstellung / Theme ───────────────────────── */
  var colors = null;
  function themeOf(v) { return str(v).toLowerCase() === 'light' ? 'light' : 'dark'; }   // alte Werte (green/amber/blue) → dunkel
  function appPrefs() {
    var a = Object.assign({}, obj(S.settings.app), obj(snap().app));
    if (S.preview) Object.assign(a, S.preview);
    return a;
  }
  function applyPrefs() {
    var a = appPrefs();
    var theme = themeOf(a.theme);
    var root = document.documentElement;
    if (root.getAttribute('data-theme') !== theme) {
      root.setAttribute('data-theme', theme);
      colors = null;
      chartDirty = true;
      scheduleChart();
      try { localStorage.setItem('gs-theme', theme); } catch (e) { /* egal */ }
    }
    Sound.enabled = a.sounds === undefined ? true : toBool(a.sounds);
    setText('menu-sound', Sound.enabled ? 'Töne ausschalten' : 'Töne einschalten');
  }

  function hexRgb(h) {
    h = str(h).trim();
    var m = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(h);
    if (!m) { var r = /rgba?\(([^)]+)\)/.exec(h); return r ? r[1].split(',').slice(0, 3).join(',') : '128,128,128'; }
    var x = m[1];
    if (x.length === 3) x = x[0] + x[0] + x[1] + x[1] + x[2] + x[2];
    return parseInt(x.slice(0, 2), 16) + ',' + parseInt(x.slice(2, 4), 16) + ',' + parseInt(x.slice(4, 6), 16);
  }
  function getColors() {
    if (colors) return colors;
    var cs = getComputedStyle(document.documentElement);
    function v(n) { return cs.getPropertyValue(n).trim(); }
    colors = {
      bg: v('--bg') || '#000', card: v('--card') || '#0c0c0c', fg: v('--fg') || '#f5f5f5', fg2: v('--fg-2') || '#8b8b8b',
      fg3: v('--fg-3') || '#5c5c5c', line: v('--line') || '#1f1f1f', line2: v('--line-2') || '#2c2c2c',
      up: v('--up') || '#16c784', down: v('--down') || '#ea3943', upInk: v('--up-ink') || '#16c784',
      downInk: v('--down-ink') || '#ea3943', warn: v('--warn') || '#f0a93b', onAccent: v('--on-accent') || '#000',
      font: v('--font') || 'sans-serif', mono: v('--mono') || 'monospace'
    };
    colors.upRgb = hexRgb(colors.up);
    colors.downRgb = hexRgb(colors.down);
    colors.cardRgb = hexRgb(colors.card);
    colors.fgRgb = hexRgb(colors.fg);
    return colors;
  }

  /* ───────────────────────── Meldungen (Toasts) ───────────────────────── */
  function toast(title, text, cls, ms) {
    var box = $('toasts');
    if (!box) return;
    /* Gleicher Text wird schon angezeigt (z. B. Server-Antwort + Ereignis) → nicht doppelt stapeln */
    var dup = Array.prototype.some.call(box.children, function (c) {
      return !c.classList.contains('out') && c._text === String(text || '');
    });
    if (dup) return;
    var t = mk('div', 'toast ' + (cls || ''));
    t._text = String(text || '');
    var now = new Date();
    t.innerHTML = '<div class="t-title"><span>' + esc(title) + '</span><span>' + pad2(now.getHours()) + ':' +
      pad2(now.getMinutes()) + '</span></div>' + (text ? '<div class="t-text">' + esc(text) + '</div>' : '');
    var gone = false;
    function close() {
      if (gone) return;
      gone = true;
      t.classList.add('out');
      setTimeout(function () { if (t.parentNode) t.parentNode.removeChild(t); }, 160);
    }
    t.addEventListener('click', close);
    box.appendChild(t);
    while (box.children.length > 4) box.removeChild(box.firstChild);
    setTimeout(close, ms || 6500);
  }

  /* ───────────────────────── Dialoge ───────────────────────── */
  var modals = [];
  function topModal() { return modals.length ? modals[modals.length - 1] : null; }
  function findModal(name) { for (var i = 0; i < modals.length; i++) if (modals[i].name === name) return modals[i]; return null; }

  /* opts: name, cls, title, body (Node|String) oder bodyEl (fertiger Container), actions: [{label, cls, value, onClick, focus}],
     extra (Node unter dem Inhalt), onKey, onCancel, onClose, closeOnBg */
  function openModal(opts) {
    closeMenu();
    var bg = mk('div', 'modal-bg');
    var m = mk('div', 'modal ' + (opts.cls || ''));
    m.setAttribute('role', 'dialog');
    m.setAttribute('aria-modal', 'true');
    var head = mk('div', 'modal-title');
    head.appendChild(mk('span', '', esc(opts.title || '')));
    var x = mk('button', 'icon-btn x', icon('x'));
    x.type = 'button';
    x.title = 'Schließen (Esc)';
    x.setAttribute('aria-label', 'Schließen');
    head.appendChild(x);
    m.setAttribute('aria-label', opts.title || 'Dialog');
    m.appendChild(head);
    var body;
    if (opts.bodyEl) {
      body = opts.bodyEl;
      body.classList.add('modal-body');
    } else {
      body = mk('div', 'modal-body');
      if (typeof opts.body === 'string') body.innerHTML = opts.body; else if (opts.body) body.appendChild(opts.body);
    }
    m.appendChild(body);
    if (opts.extra) m.appendChild(opts.extra);
    if (opts.actions && opts.actions.length) {
      var acts = mk('div', 'modal-actions');
      opts.actions.forEach(function (a) {
        var b = mk('button', 'btn ' + (a.cls || ''), esc(a.label));
        b.type = 'button';
        b.addEventListener('click', function () { if (a.onClick) a.onClick(api); else api.close(a.value); });
        a.el = b;
        acts.appendChild(b);
      });
      m.appendChild(acts);
    }
    bg.appendChild(m);
    var prevFocus = document.activeElement;
    var api = {
      name: opts.name || '', el: m, bg: bg, body: body, opts: opts, closed: false,
      close: function (val) {
        if (api.closed) return;
        api.closed = true;
        var i = modals.indexOf(api);
        if (i >= 0) modals.splice(i, 1);
        if (bg.parentNode) bg.parentNode.removeChild(bg);
        if (prevFocus && prevFocus.focus && document.contains(prevFocus)) { try { prevFocus.focus({ preventScroll: true }); } catch (e) { /* egal */ } }
        if (opts.onClose) opts.onClose(val);
      },
      cancel: function () { if (opts.onCancel) opts.onCancel(api); else api.close(undefined); }
    };
    x.addEventListener('click', function () { api.cancel(); });
    bg.addEventListener('mousedown', function (e) { if (e.target === bg && opts.closeOnBg !== false) api.cancel(); });
    modals.push(api);
    $('modal-root').appendChild(bg);
    var focusEl = (opts.actions || []).filter(function (a) { return a.focus; })[0];
    setTimeout(function () {
      var f = focusEl && focusEl.el ? focusEl.el : m.querySelector('[data-autofocus]') || m.querySelector('.btn.primary') || x;
      try { f.focus({ preventScroll: true }); } catch (e) { /* egal */ }
    }, 0);
    return api;
  }
  function trapTab(e, m) {
    var f = Array.prototype.filter.call(m.el.querySelectorAll('button, input, select, textarea, a[href], [tabindex]:not([tabindex="-1"])'),
      function (n) { return !n.disabled && n.offsetParent !== null; });
    if (!f.length) return;
    var first = f[0], last = f[f.length - 1];
    if (e.shiftKey && (document.activeElement === first || !m.el.contains(document.activeElement))) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && (document.activeElement === last || !m.el.contains(document.activeElement))) { e.preventDefault(); first.focus(); }
  }

  /* Bestätigungsdialog → Promise<boolean>. Tasten: J/Y = ja, N = nein, Esc = abbrechen */
  function confirmBox(o) {
    return new Promise(function (resolve) {
      var done = false;
      function fin(v) { if (!done) { done = true; resolve(!!v); } }
      openModal({
        name: 'confirm', cls: 'confirm ' + (o.kind || ''), title: o.title || 'Bestätigen',
        body: '<div class="confirm-head"><div class="confirm-icon">' + icon(o.icon || 'info') + '</div><div class="confirm-text">' + o.html + '</div></div>',
        actions: [
          { label: o.cancelLabel || 'Abbrechen', value: false, focus: !!o.focusCancel },
          { label: o.okLabel || 'Ja, ausführen', value: true, cls: o.okCls || 'primary', focus: !o.focusCancel }
        ],
        onKey: function (e, m) {
          var k = e.key.toLowerCase();
          if (k === 'j' || k === 'y') { e.preventDefault(); m.close(true); }
          else if (k === 'n') { e.preventDefault(); m.close(false); }
        },
        onClose: fin
      });
    });
  }

  /* ───────────────────────── REST ───────────────────────── */
  async function post(path, body, retried) {
    var r, j = null;
    try {
      r = await fetch(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Token': TOKEN },
        body: JSON.stringify(body || {}),
        cache: 'no-store'
      });
    } catch (e) {
      throw new Error('Keine Verbindung zum Bot-Server.');
    }
    try { j = await r.json(); } catch (e) { j = null; }
    if (r.status === 403 && !retried) {
      if (await refreshToken()) return post(path, body, true);
    }
    if (!r.ok || !j || j.ok === false) {
      var msg = (j && (j.error || j.message)) || (r.status === 403 ? 'Zugriff verweigert – bitte Fenster neu laden.' : 'Server-Fehler (HTTP ' + r.status + ')');
      var err = new Error(msg);
      err.data = j;
      throw err;
    }
    return j;
  }
  async function getJSON(path) {
    var r = await fetch(path, { cache: 'no-store' });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return r.json();
  }

  /* ───────────────────────── Aktionen ───────────────────────── */
  function caps() {
    var s = snap(), st = s.status || null, c = S.connected && !!S.snap;
    var live = st === 'RUNNING' || st === 'PAUSED';
    var tk = s.tick;
    var hasTick = !!(tk && isNum(tk.bid) && isNum(tk.ask));
    return {
      help: true,
      setup: S.connected,
      csv: S.connected,
      sound: true,
      quit: S.connected,
      start: c && (st === 'STOPPED' || st === 'ERROR' || st === null) && !S.busy.start,
      stop: c && ['STARTING', 'RUNNING', 'PAUSED', 'HALTED', 'ERROR'].indexOf(st) >= 0 && !S.busy.stop,
      pause: c && live && !S.busy.pause,
      buy: c && live && hasTick && !S.busy.trade,
      sell: c && live && hasTick && !S.busy.trade,
      panic: c && (live || st === 'HALTED' || botPositions().length > 0) && !S.busy.panic
    };
  }
  function isPaused() { var s = snap(); return s.status === 'PAUSED' || s.paused === true; }

  async function run(act, path, body, okTitle, quietOk) {
    S.busy[act] = true;
    renderControls();
    try {
      var r = await post(path, body);
      if (r.message && !quietOk) toast(okTitle || 'Erledigt', r.message, 'up', 4500);
      return r;
    } catch (e) {
      toast('Fehler', e.message, 'down', 9000);
      Sound.play('error');
      return null;
    } finally {
      S.busy[act] = false;
      renderControls();
    }
  }

  var ACTIONS = {
    help: openHelp,
    setup: openSetup,
    csv: exportCsv,
    sound: toggleSound,
    start: function () { return run('start', '/api/bot/start', { risk_pct: riskPick.value() }, 'Start'); },
    pause: function () {
      var p = isPaused();
      return run('pause', '/api/bot/pause', { paused: !p }, p ? 'Weiter' : 'Pause');
    },
    stop: async function () {
      var n = botPositions().length;
      if (n) {
        var closeOnExit = toBool(env().CLOSE_ON_EXIT);
        var ok = await confirmBox({
          title: 'Bot stoppen', icon: 'stop', kind: 'warn',
          html: '<p><b>Bot wirklich stoppen?</b></p><p class="dim">' + n + ' offene Position' + (n === 1 ? '' : 'en') + '. ' +
            (closeOnExit ? 'Laut Einstellung „Beim Stoppen schließen“ werden sie dabei geschlossen.'
              : 'Sie bleiben offen und sind durch Stop-Loss und Take-Profit beim Broker geschützt.') + '</p>',
          okLabel: 'Ja, stoppen'
        });
        if (!ok) return;
      }
      return run('stop', '/api/bot/stop', {}, 'Stop');
    },
    buy: function () { return manualTrade('BUY'); },
    sell: function () { return manualTrade('SELL'); },
    panic: async function () {
      var n = botPositions().length;
      var ok = await confirmBox({
        title: 'Panik – alles schließen', icon: 'alert', kind: 'danger', okCls: 'danger', focusCancel: true,
        html: '<p><b>Bot sofort pausieren und ' + (n ? (n === 1 ? 'die offene Bot-Position' : 'alle ' + n + ' Bot-Positionen') : 'alle Bot-Positionen') +
          ' zum Marktpreis schließen?</b></p><p class="dim">Danach eröffnet der Bot keine neuen Trades, bis du „Weiter“ drückst.</p>',
        okLabel: 'Ja, alles schließen'
      });
      if (!ok) return;
      Sound.play('alarm');
      return run('panic', '/api/bot/panic', {}, 'Panik');
    },
    quit: doQuit
  };

  /* Warum eine Taste gerade nichts tut (Tastenkürzel bei gesperrter Aktion) */
  function whyNot(act) {
    var s = snap(), st = s.status;
    if (!S.connected) return 'Keine Verbindung zum Bot-Server – bitte kurz warten.';
    if (S.busy[act] || ((act === 'buy' || act === 'sell') && S.busy.trade)) return 'Wird gerade ausgeführt …';
    var name = { start: 'Start', stop: 'Stop', pause: 'Pause', buy: 'Kaufen', sell: 'Verkaufen', panic: 'Panik' }[act] || 'Diese Aktion';
    if (act === 'start') return st === 'STARTING' ? 'Der Bot startet bereits …' : 'Der Bot läuft bereits.';
    if (act === 'stop') return 'Der Bot läuft nicht – Stop ist nicht nötig.';
    if (st === 'HALTED' && (act === 'buy' || act === 'sell' || act === 'pause'))
      return name + ' ist nicht möglich – der Handel ist angehalten' + (s.halted_reason ? ': ' + s.halted_reason : '') + '.';
    if (act === 'pause' || act === 'buy' || act === 'sell') {
      if (st !== 'RUNNING' && st !== 'PAUSED') return name + ' ist nicht möglich – der Bot läuft nicht.';
      return name + ' ist nicht möglich – noch kein aktueller Kurs.';
    }
    if (act === 'panic') return 'Panik ist nicht nötig – der Bot läuft nicht und es sind keine Bot-Positionen offen.';
    return 'Gerade nicht verfügbar.';
  }

  function trigger(act) {
    var c = caps();
    if (c[act] === false) { Sound.play('error'); toast('Nicht möglich', whyNot(act), 'warn', 4500); return; }
    var fn = ACTIONS[act];
    if (!fn) return;
    Promise.resolve(fn()).catch(function (e) { toast('Fehler', e && e.message ? e.message : String(e), 'down'); });
  }

  function lotModeOf(v) {
    v = str(v).toLowerCase();
    return v === 'fix' || v === 'fixed' ? 'fix' : v === 'max' ? 'max' : v === 'risk' ? 'risk' : '';
  }
  function riskPct() {
    var g = objOrNull(snap().guard);
    var p = g ? toNum(g.risk_pct) : null;
    if (p === null) p = toNum(env().RISK_PER_TRADE_PCT);
    return p;
  }
  function trendText(t) {
    t = str(t).toUpperCase();
    return t === 'UP' ? 'aufwärts' : t === 'DOWN' ? 'abwärts' : t === 'FLAT' ? 'seitwärts' : '';
  }

  async function manualTrade(side) {
    var s = snap(), tk = s.tick || {}, d = digits();
    var buy = side === 'BUY';
    var px = buy ? tk.ask : tk.bid;
    var g = objOrNull(s.guard), n = objOrNull(s.news);
    var lm = lotModeOf((g && g.lot_mode) || s.lot_mode || env().lot_mode);
    var vol = toNum(s.volume);
    var size;
    if (lm === 'risk') {
      var rp = riskPct(), re = g ? toNum(g.risk_eur) : null;
      size = 'automatisch – Risiko ' + (rp !== null ? fmt(rp, 1) + ' %' : 'pro Trade') + (re !== null ? ' (≈ ' + fmt(re, 2) + curSfx() + ')' : '');
    } else if (vol !== null) size = fmt(vol, 2) + ' Lot' + (lm === 'max' ? ' (maximale Margin)' : lm === 'fix' ? ' (fest)' : '');
    else size = 'automatische Größe';
    var warn = '';
    if (n && n.enabled !== false && n.level === 'STOPP') {
      warn += '<div class="callout down"><b>News-Stopp aktiv:</b> ' + esc(n.reason || 'wichtige Nachrichten') +
        '<br>Der Bot selbst eröffnet gerade keine Trades. Manuell ist es möglich, aber riskant.</div>';
    } else if (n && n.enabled !== false && n.level === 'VORSICHT') {
      var b = toNum(n.bias);
      var against = b !== null && Math.abs(b) >= 0.5 && ((buy && b < 0) || (!buy && b > 0));
      warn += '<div class="callout warn"><b>News: Vorsicht.</b> ' + esc(n.reason || '') +
        (against ? '<br>Die Nachrichtenlage spricht eher gegen einen ' + (buy ? 'Kauf' : 'Verkauf') + ' (' + esc(n.bias_text || 'Gold-Tendenz') + ').' : '') + '</div>';
    }
    if (g && g.trend) {
      var t15 = str(g.trend.m15).toUpperCase();
      if ((buy && t15 === 'DOWN') || (!buy && t15 === 'UP'))
        warn += '<div class="callout warn">Der M15-Trend zeigt ' + trendText(t15) + ' – ein ' + (buy ? 'Kauf' : 'Verkauf') + ' läuft gegen den Trend.</div>';
    }
    if (lm === 'max') warn += '<div class="callout down">Positionsgröße „Maximale Margin“ ist <b>sehr riskant</b> – ein Stop-Loss kann einen großen Teil des Kontos kosten.</div>';
    var ok = await confirmBox({
      title: buy ? 'Manuell kaufen' : 'Manuell verkaufen',
      icon: buy ? 'up' : 'down', kind: buy ? 'buy' : 'sell', okCls: buy ? 'buy' : 'sell',
      focusCancel: !!(n && n.level === 'STOPP'),
      html: '<p><b>' + esc(fmtSymbol(s.symbol)) + ' jetzt ' + (buy ? 'kaufen (Long)' : 'verkaufen (Short)') + '?</b></p>' +
        '<table><tr><td>' + (buy ? 'Kaufkurs (Ask)' : 'Verkaufskurs (Bid)') + '</td><td class="num">ca. ' + esc(fmt(px, d)) + '</td></tr>' +
        '<tr><td>Positionsgröße</td><td>' + esc(size) + '</td></tr>' +
        '<tr><td>Schutz</td><td>Stop-Loss &amp; Take-Profit setzt der Bot</td></tr></table>' + warn +
        '<p class="dim">Der Trade wird sofort zum Marktpreis ausgeführt.</p>',
      okLabel: buy ? 'Kaufen' : 'Verkaufen'
    });
    if (!ok) return;
    /* Bei Live-Verbindung meldet das Ereignis „Position eröffnet“ (mit SL/TP) den Trade –
       die Server-Antwort nicht zusätzlich als zweite, fast gleiche Meldung anzeigen. */
    var viaEvent = !!S.connected;
    var r = await run('trade', '/api/trade', { side: side }, buy ? 'Kauf' : 'Verkauf', viaEvent);
    if (r && !r.message && !viaEvent) toast(buy ? 'Kauf' : 'Verkauf', 'Order gesendet.', 'up');
  }

  function exportCsv() {
    var a = document.createElement('a');
    var d = new Date();
    a.href = '/api/trades.csv';
    a.download = 'gold-scalper-trades-' + d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + '.csv';
    a.style.display = 'none';
    document.body.appendChild(a);
    a.click();
    setTimeout(function () { a.remove(); }, 100);
    var n = arr(snap().closed).length;
    toast('CSV-Export', n ? 'Die Trade-Liste wird gespeichert – zu finden im Ordner „Downloads“.'
      : 'Noch keine abgeschlossenen Trades – die Datei enthält nur die Kopfzeile.', '', 5500);
  }

  async function toggleSound() {
    var on = !Sound.enabled;
    S.preview = null;
    Sound.enabled = on;
    S.settings.app = Object.assign({}, S.settings.app, { sounds: on });
    if (S.snap && S.snap.app) S.snap.app.sounds = on;
    applyPrefs();
    if (on) { Sound.unlock(); Sound.play('info'); }
    try {
      await post('/api/settings', { app: { sounds: on } });
      toast('Töne', on ? 'Töne sind an.' : 'Töne sind aus.', '', 3000);
    } catch (e) {
      toast('Fehler', 'Einstellung konnte nicht gespeichert werden: ' + e.message, 'down');
    }
  }

  async function doQuit() {
    var closeOnExit = toBool(env().CLOSE_ON_EXIT);
    var lidOn = obj(snap().app).lid_mode === true;
    var ok = await confirmBox({
      title: 'App beenden', icon: 'stop', kind: 'danger', okCls: 'danger', focusCancel: true,
      html: '<p><b>Gold Scalper wirklich beenden?</b></p><p class="dim">Der Bot wird gestoppt und handelt nicht mehr. ' +
        (closeOnExit ? 'Offene Positionen werden laut Einstellung geschlossen.'
          : 'Offene Positionen bleiben durch Stop-Loss und Take-Profit beim Broker geschützt.') +
        '<br>Neu starten: „Gold Scalper“ auf dem Schreibtisch doppelklicken.</p>' +
        (lidOn ? '<div class="callout warn"><b>Der Deckel-Modus bleibt aktiv</b> – der Mac schläft beim Zuklappen nicht ein (Wärme, Akku!). ' +
          'Vorher ausschalten: Einstellungen → App &amp; Mac.</div>' : ''),
      okLabel: 'Beenden'
    });
    if (!ok) return;
    S.quitting = true;
    try { await post('/api/server/quit', {}); } catch (e) { /* Server beendet sich evtl. vor der Antwort */ }
    try { if (ws) ws.close(); } catch (e) { /* egal */ }
    S.connected = false;
    showOverlay('quit');
    render();
    setTimeout(function () { try { window.close(); } catch (e) { /* egal */ } }, 1500);
  }

  /* Einmaliger Hinweis (z. B. Sicherheits-Update) → „Verstanden“ */
  function noticeText() {
    var n = snap().notice;
    if (n && typeof n === 'object') n = n.text || n.message || '';
    return typeof n === 'string' ? n.trim() : '';
  }
  async function ackNotice() {
    var t = noticeText();
    if (!t) return;
    S.noticeAcked = t;
    renderNotice();
    try {
      await post('/api/notice/ack', {});
    } catch (e) {
      S.noticeAcked = '';
      renderNotice();
      toast('Fehler', 'Hinweis konnte nicht bestätigt werden: ' + e.message, 'down');
    }
  }
  $('notice-ack').addEventListener('click', function () { ackNotice(); });

  /* ───────────────────────── Menü ───────────────────────── */
  function closeMenu() {
    var m = $('menu');
    if (m && !m.hidden) { m.hidden = true; $('menu-btn').setAttribute('aria-expanded', 'false'); }
  }
  $('menu-btn').addEventListener('click', function (e) {
    e.stopPropagation();
    var m = $('menu');
    m.hidden = !m.hidden;
    this.setAttribute('aria-expanded', m.hidden ? 'false' : 'true');
    if (!m.hidden) { var b = m.querySelector('button'); if (b) b.focus(); }
  });
  document.addEventListener('click', function (e) {
    var m = $('menu');
    if (m && !m.hidden && !m.contains(e.target)) closeMenu();
    var b = e.target.closest ? e.target.closest('[data-act]') : null;
    if (b && !b.disabled && !(b.closest && b.closest('.modal'))) {
      closeMenu();
      trigger(b.getAttribute('data-act'));
    }
  });
  $('n-events').addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('[data-ev-more]') : null;
    if (!b) return;
    S.evAll = !S.evAll;
    renderNews();
  });
  $('h-news').addEventListener('click', function () {
    var p = $('p-news');
    if (p && p.scrollIntoView) p.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  });

  /* ───────────────────────── Tastatur ───────────────────────── */
  var FKEYS = { 1: 'help', 2: 'setup', 3: 'csv', 4: 'sound', 5: 'start', 6: 'pause', 7: 'stop', 8: 'buy', 9: 'sell', 10: 'panic', 12: 'quit' };
  document.addEventListener('keydown', function (e) {
    var m = topModal();
    if (m) {
      if (e.key === 'Escape') { e.preventDefault(); m.cancel(); return; }
      if (e.key === 'Tab') { trapTab(e, m); return; }
      if (/^F\d{1,2}$/.test(e.key)) e.preventDefault();
      var tag = (e.target && e.target.tagName) || '';
      if (m.opts.onKey && !(tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') || (m.opts.onKey && (e.ctrlKey || e.metaKey))) m.opts.onKey(e, m);
      return;
    }
    var menu = $('menu');
    if (e.key === 'Escape' && menu && !menu.hidden) { closeMenu(); $('menu-btn').focus(); return; }
    var f = null;
    var fm = /^F(\d{1,2})$/.exec(e.key);
    if (fm) f = +fm[1];
    else if (e.altKey && !e.ctrlKey && !e.metaKey) {
      var dm = /^Digit(\d)$/.exec(e.code || '');
      if (dm) f = +dm[1] || 10;
      else if (e.code === 'KeyQ') f = 12;
    }
    if (f && FKEYS[f]) {
      e.preventDefault();
      if (e.repeat) return;
      trigger(FKEYS[f]);
    }
  });

  /* ───────────────────────── Hilfe ───────────────────────── */
  function openHelp() {
    if (findModal('help')) return;
    var tpl = $('tpl-help');
    var body = tpl && tpl.content ? tpl.content.cloneNode(true) : mk('div', '', 'Hilfe nicht gefunden.');
    var wrap = mk('div');
    wrap.appendChild(body);
    openModal({
      name: 'help', cls: 'help-modal', title: 'Hilfe', body: wrap,
      actions: [{ label: 'Verstanden', cls: 'primary', focus: true }]
    });
  }

  /* ───────────────────────── Einstellungen (dynamisch aus SCHEMA) ───────────────────────── */
  function normSettings(s) {
    s = obj(s);
    if (!s.env && !s.app) return { env: clone(s) || {}, app: {}, flat: true };
    return { env: clone(obj(s.env)), app: clone(obj(s.app)) };
  }
  function fieldScope(f) { return f.scope === 'app' ? 'app' : 'env'; }
  /* „Prozent“ = Wert wird als Anteil (0–1) gespeichert und ×100 angezeigt. Felder, deren Wert
     schon in Prozent vorliegt (z. B. RISK_PER_TRADE_PCT 0,1–5), haben max > 1 → keine Umrechnung. */
  function isPercent(f) {
    var flag = !!(f.percent || f.as_percent || f.display === 'percent' || f.format === 'percent' || f.unit === '%');
    if (!flag) return false;
    var mx = toNum(f.max);
    if (mx !== null) return mx <= 1;
    var mn = toNum(f.min), df = toNum(f.default);
    return !(df !== null && Math.abs(df) > 1) && !(mn !== null && mn > 1);
  }
  function isNullable(f) {
    return !!(f.nullable || f.allow_empty || f.allow_null || f.allow_none || f.optional || f.auto || f.auto_label || f.null_label ||
      (f.type === 'number' && f.default === null));
  }
  function optList(f) {
    return arr(f.options).map(function (o) {
      if (o && typeof o === 'object') return { value: String(o.value), label: o.label != null ? String(o.label) : String(o.value), help: o.help || o.hint || '' };
      return { value: String(o), label: String(o), help: '' };
    });
  }
  function normVal(f, v) {
    switch (f.type) {
      case 'bool': return v == null ? false : toBool(v);
      case 'number': return toNum(v);
      case 'multi':
        if (Array.isArray(v)) return v.map(String).filter(function (x) { return x !== ''; });
        if (typeof v === 'string') return v.split(',').map(function (x) { return x.trim(); }).filter(Boolean);
        return [];
      case 'select': {
        var o = optList(f);
        var sv = v == null ? '' : String(v);
        if (o.length && !o.some(function (x) { return x.value === sv; })) {
          var ci = o.filter(function (x) { return x.value.toLowerCase() === sv.toLowerCase(); })[0];
          if (ci) return ci.value;
        }
        return sv;
      }
      default: return v == null ? '' : String(v);
    }
  }
  function readVal(f, st) {
    var sc = obj(st[fieldScope(f)]);
    var v;
    if (Object.prototype.hasOwnProperty.call(sc, f.key)) v = sc[f.key];
    else if (Object.prototype.hasOwnProperty.call(obj(st.env), f.key)) v = st.env[f.key];
    else if (Object.prototype.hasOwnProperty.call(obj(st.app), f.key)) v = st.app[f.key];
    else v = f.default;
    if (f.type === 'number' && v === '') v = null;
    var nv = normVal(f, v);
    if (f.type === 'select' && optList(f).length && !optList(f).some(function (o) { return o.value === nv; })) {
      /* unbekannter Altwert (z. B. Farbschema „green“) → Standard bzw. erste Option */
      var dv = normVal(f, f.default != null ? f.default : optList(f)[0].value);
      if (f.key === 'theme') dv = themeOf(nv) === 'light' ? 'light' : (optList(f).some(function (o) { return o.value === 'dark'; }) ? 'dark' : dv);
      nv = optList(f).some(function (o) { return o.value === dv; }) ? dv : optList(f)[0].value;
    }
    return nv;
  }
  function stepDecimals(step) {
    step = toNum(step);
    if (step === null || step <= 0) return 2;
    var s = String(step);
    if (s.indexOf('e-') >= 0) return parseInt(s.split('e-')[1], 10);
    var i = s.indexOf('.');
    return i < 0 ? 0 : s.length - i - 1;
  }

  function openSetup() {
    if (findModal('setup')) return;
    var built = false;
    function go(schema, settings) {
      if (built) return;
      built = true;
      if (!arr(schema).length) { toast('Einstellungen', 'Keine Einstellungen verfügbar.', 'warn'); return; }
      buildSetup(arr(schema), settings);
    }
    getJSON('/api/settings').then(function (r) {
      if (r && arr(r.schema).length) S.schema = r.schema;
      if (r && r.settings) S.settings = normSettings(r.settings);
      if (r && arr(r.groups).length) S.groups = r.groups.map(String);
      go(S.schema, S.settings);
    }).catch(function () {
      if (S.schema.length) go(S.schema, S.settings);
      else toast('Fehler', 'Einstellungen konnten nicht geladen werden.', 'down');
    });
  }

  function buildSetup(schema, settings) {
    var fields = schema.filter(function (f) { return f && f.key && f.hidden !== true && HIDDEN_FIELDS.indexOf(f.key) < 0; }).map(function (f) {
      var n = Object.assign({}, f);
      n.type = ['bool', 'number', 'select', 'multi', 'text', 'password'].indexOf(f.type) >= 0 ? f.type : 'text';
      n.group = f.group || 'Allgemein';
      n.label = f.label || f.key;
      return n;
    });
    var groups = [], byGroup = {};
    fields.forEach(function (f) {
      if (!byGroup[f.group]) { byGroup[f.group] = []; groups.push(f.group); }
      byGroup[f.group].push(f);
    });
    if (S.groups.length) {
      groups.sort(function (a, b) {
        var ia = S.groups.indexOf(a), ib = S.groups.indexOf(b);
        if (ia < 0) ia = 999 + groups.indexOf(a);
        if (ib < 0) ib = 999 + groups.indexOf(b);
        return ia - ib;
      });
    }
    var orig = {}, val = {}, ctl = {}, lastNum = {};
    fields.forEach(function (f) { orig[f.key] = readVal(f, settings); val[f.key] = clone(orig[f.key]); });

    var body = mk('div', 'setup-body');
    var nav = mk('nav', 'setup-nav');
    nav.setAttribute('aria-label', 'Bereiche');
    var list = mk('div', 'setup-fields');
    body.appendChild(nav);
    body.appendChild(list);
    var navBtns = [], sections = [], active = 0;
    groups.forEach(function (g, gi) {
      var b = mk('button', gi === 0 ? 'active' : '', '<span>' + esc(g) + '</span><i class="mark"></i>');
      b.type = 'button';
      b.addEventListener('click', function () { setActive(gi); });
      nav.appendChild(b);
      navBtns.push(b);
      var sec = mk('section', 'sgroup');
      sec.appendChild(mk('h3', '', esc(g)));
      if (GROUP_SUB[g]) sec.appendChild(mk('div', 'g-sub', esc(GROUP_SUB[g])));
      byGroup[g].forEach(function (f) { sec.appendChild(fieldRow(f)); });
      sec.hidden = gi !== 0;
      list.appendChild(sec);
      sections.push(sec);
    });
    nav.appendChild(mk('div', 'nav-hint', 'Farbschema und Töne siehst bzw. hörst du sofort als Vorschau. Gespeichert wird erst mit „Speichern“.'));
    function setActive(i) {
      active = i;
      navBtns.forEach(function (b, j) { b.classList.toggle('active', i === j); });
      sections.forEach(function (s, j) { s.hidden = i !== j; });
      list.scrollTop = 0;
    }

    var foot = mk('div', 'setup-foot');
    var msg = mk('div', 'setup-msg');
    var actions = mk('div', 'modal-actions');
    var left = mk('div', 'left', '⌘ + Enter speichert · Esc verwirft');
    var right = mk('div', 'right');
    var bCancel = mk('button', 'btn', 'Abbrechen');
    var bSave = mk('button', 'btn primary', 'Speichern');
    bCancel.type = bSave.type = 'button';
    right.appendChild(bCancel);
    right.appendChild(bSave);
    actions.appendChild(left);
    actions.appendChild(right);
    foot.appendChild(msg);
    foot.appendChild(actions);

    var modal = openModal({
      name: 'setup', cls: 'setup', title: 'Einstellungen', bodyEl: body, extra: foot,
      closeOnBg: false,
      onCancel: function (m) { S.preview = null; applyPrefs(); m.close(false); },
      onKey: function (e) {
        if ((e.ctrlKey || e.metaKey) && (e.key === 'Enter' || e.key.toLowerCase() === 's')) { e.preventDefault(); save(); }
      }
    });
    bCancel.addEventListener('click', function () { modal.cancel(); });
    bSave.addEventListener('click', function () { save(); });
    refreshAll();
    setTimeout(function () { try { navBtns[0].focus({ preventScroll: true }); } catch (e) { /* egal */ } }, 30);

    /* ---- Felder ---- */
    function fieldRow(f) {
      var row = mk('div', 'sfield');
      row.dataset.key = f.key;
      var lab = mk('div', 'sf-label', '<span class="sf-name">' + esc(f.label) + '</span><span class="sf-changed">geändert</span>');
      lab.title = f.key;
      var c = mk('div', 'sf-ctrl');
      row.appendChild(lab);
      row.appendChild(c);
      var err = mk('div', 'sf-err');
      err.hidden = true;
      var item = { f: f, row: row, err: err, refresh: function () {} };
      ctl[f.key] = item;
      if (f.type === 'bool') buildBool(f, c, item);
      else if (f.type === 'number') buildNumber(f, c, item);
      else if (f.type === 'select') buildSelect(f, c, item);
      else if (f.type === 'multi') buildMulti(f, c, item);
      else buildText(f, c, item);
      if (f.help) row.appendChild(mk('div', 'sf-help', esc(f.help)));
      if (f.key === 'autostart_login') row.appendChild(mk('div', 'sf-help', 'Startet den Bot-Server unsichtbar bei jeder Anmeldung am Mac – die Oberfläche öffnest du dann über das Symbol auf dem Schreibtisch.'));
      var wa = f.type === 'number' ? toNum(f.warn_above) : null;
      if (wa === null && f.type === 'number' && Object.prototype.hasOwnProperty.call(WARN_ABOVE, f.key)) wa = WARN_ABOVE[f.key];
      if (f.key === 'lid_mode') row.appendChild(lidWarning(f));
      else if (wa !== null) {
        /* Warnung nur oberhalb der Schwelle (z. B. Einsatz > 10 %) */
        item.warnAt = wa;
        item.warnEl = mk('div', 'sf-warn down');
        item.warnEl.hidden = true;
        row.appendChild(item.warnEl);
      }
      else if (f.warning) row.appendChild(mk('div', 'sf-warn' + (/riskant|gefähr|verlust/i.test(f.warning) ? ' down' : ''), esc(f.warning)));
      row.appendChild(err);
      return row;
    }
    function lidWarning(f) {
      var a = obj(snap().app);
      var status = a.lid_mode === true ? '<b>aktiv</b>' : a.lid_mode === false ? 'aus' : 'unbekannt';
      return mk('div', 'sf-warn',
        '<b>Achtung:</b> ' + (f.warning ? esc(f.warning) + ' ' : '') +
        'Beim Einschalten fragt macOS nach deinem <b>Admin-Passwort</b>. Zugeklappt nur mit ' +
        '<b>Netzteil</b> und auf einer harten, freien Unterlage betreiben – das MacBook kann warm werden. ' +
        'Nicht in Taschen oder unter Decken! Aktueller Status: ' + status +
        (a.is_macos === false ? '<br>Hinweis: Diese Funktion gibt es nur auf dem Mac.' : ''));
    }
    function changed(key) {
      var item = ctl[key];
      item.row.classList.toggle('dirty', !same(val[key], orig[key]));
      var f = item.f;
      if (fieldScope(f) === 'app' && (key === 'theme' || key === 'sounds')) {
        S.preview = Object.assign({}, S.preview || {});
        S.preview[key] = val[key];
        applyPrefs();
        if (key === 'sounds' && val[key]) { Sound.unlock(); Sound.play('info'); }
      }
      if (key === 'CAUTION_LEVEL') fields.forEach(function (x) { if (x.type === 'number') ctl[x.key].refresh(); });
      validateField(key);
      refreshDeps();
      updateNote();
      updateMarks();
    }
    function buildBool(f, c, item) {
      var b = mk('button', 'switch');
      b.type = 'button';
      b.setAttribute('role', 'switch');
      b.setAttribute('aria-label', f.label);
      item.refresh = function () {
        var on = !!val[f.key];
        b.setAttribute('aria-checked', on ? 'true' : 'false');
        b.title = on ? 'An' : 'Aus';
        b.disabled = !!item.disabled;
      };
      b.addEventListener('click', function () { val[f.key] = !val[f.key]; item.refresh(); changed(f.key); });
      c.appendChild(b);
    }
    function buildSelect(f, c, item) {
      var opts = optList(f);
      if (opts.length > 6) {
        var sel = mk('select', 'inp');
        opts.forEach(function (o) { var op = mk('option', '', esc(o.label)); op.value = o.value; sel.appendChild(op); });
        sel.addEventListener('change', function () { val[f.key] = sel.value; changed(f.key); });
        item.refresh = function () { sel.value = val[f.key]; sel.disabled = !!item.disabled; };
        c.appendChild(sel);
        return;
      }
      var segmented = opts.length <= 3 && opts.every(function (o) { return o.label.length <= 16 && !o.help; });
      var wrap = mk('div', segmented ? 'seg' : 'opt-list');
      wrap.setAttribute('role', 'radiogroup');
      wrap.setAttribute('aria-label', f.label);
      if (!segmented) item.row.classList.add('wide');
      var btns = opts.map(function (o) {
        var b = mk('button', segmented ? '' : 'opt', segmented ? esc(o.label)
          : '<span class="radio"></span><span>' + esc(o.label) + (o.help ? '<br><span class="dim">' + esc(o.help) + '</span>' : '') + '</span>');
        b.type = 'button';
        b.setAttribute('role', 'radio');
        b.addEventListener('click', function () { val[f.key] = o.value; item.refresh(); changed(f.key); });
        wrap.appendChild(b);
        return { b: b, o: o };
      });
      item.refresh = function () {
        btns.forEach(function (x) {
          var on = val[f.key] === x.o.value;
          x.b.setAttribute('aria-checked', on ? 'true' : 'false');
          x.b.classList.toggle('on', on);
          x.b.disabled = !!item.disabled;
        });
      };
      c.appendChild(wrap);
    }
    function buildMulti(f, c, item) {
      var opts = optList(f);
      item.row.classList.add('wide');
      var wrap = mk('div', 'chips');
      var btns = opts.map(function (o) {
        var b = mk('button', 'chip', esc(o.label));
        b.type = 'button';
        b.setAttribute('role', 'checkbox');
        b.addEventListener('click', function () {
          var cur = arr(val[f.key]).slice();
          var i = cur.indexOf(o.value);
          if (i >= 0) cur.splice(i, 1); else cur.push(o.value);
          val[f.key] = opts.map(function (x) { return x.value; }).filter(function (v) { return cur.indexOf(v) >= 0; });
          item.refresh();
          changed(f.key);
        });
        wrap.appendChild(b);
        return { b: b, o: o };
      });
      var hint = mk('span', 'range-hint');
      item.refresh = function () {
        var cur = arr(val[f.key]);
        btns.forEach(function (x) {
          var on = cur.indexOf(x.o.value) >= 0;
          x.b.setAttribute('aria-checked', on ? 'true' : 'false');
          x.b.disabled = !!item.disabled;
        });
        hint.textContent = cur.length ? '' : (f.empty_label || 'Keine Auswahl = alle');
      };
      c.appendChild(wrap);
      c.appendChild(hint);
    }
    function buildText(f, c, item) {
      var inp = mk('input', 'inp text');
      var secret = f.type === 'password';
      var stored = secret ? val[f.key] : null;   // Platzhalter vom Server ("gespeichert"), nie das Passwort
      inp.type = secret ? 'password' : 'text';
      inp.spellcheck = false;
      inp.autocomplete = secret ? 'new-password' : 'off';
      if (secret) inp.placeholder = stored ? 'gespeichert – leer lassen = unverändert' : 'Passwort eingeben';
      else if (f.placeholder) inp.placeholder = f.placeholder;
      inp.addEventListener('input', function () {
        val[f.key] = (secret && inp.value === '') ? stored : inp.value;
        changed(f.key);
      });
      item.refresh = function () {
        if (!secret && inp.value !== val[f.key]) inp.value = val[f.key];
        inp.disabled = !!item.disabled;
      };
      c.appendChild(inp);
    }
    function buildNumber(f, c, item) {
      var pct = isPercent(f), mul = pct ? 100 : 1;
      var step = toNum(f.step);
      if (step === null || step <= 0) step = 1;
      var dispStep = step * mul;
      var dec = stepDecimals(Number(dispStep.toFixed(6)));
      var min = toNum(f.min), max = toNum(f.max);
      var nullable = isNullable(f);
      var unit = pct ? '%' : (f.unit || '');
      var autoLabel = String(f.null_label || f.auto_label || f.empty_label || 'Auto');
      var box = mk('div', 'stepper');
      var minus = mk('button', 'step', '−'), plus = mk('button', 'step', '+');
      minus.type = plus.type = 'button';
      minus.title = 'weniger';
      plus.title = 'mehr';
      minus.tabIndex = plus.tabIndex = -1;
      var inp = mk('input', 'inp');
      inp.type = 'text';
      inp.inputMode = 'decimal';
      inp.autocomplete = 'off';
      inp.spellcheck = false;
      inp.setAttribute('aria-label', f.label);
      var auto = null;
      if (nullable) {
        auto = mk('button', 'chip auto', esc(autoLabel));
        auto.type = 'button';
        auto.setAttribute('role', 'checkbox');
        auto.title = 'Automatisch – Wert ergibt sich aus Profil bzw. Vorsichtsstufe';
        auto.addEventListener('click', function () {
          if (val[f.key] === null) {
            var d = lastNum[f.key];
            if (d == null) d = autoValue();
            if (d == null) d = toNum(f.default);
            if (d == null) d = min != null && max != null ? Number(((min + max) / 2).toFixed(dec + 2)) : (min != null ? min : 0);
            val[f.key] = d;
            item.badInput = false;
          } else {
            lastNum[f.key] = val[f.key];
            val[f.key] = null;
            item.badInput = false;
          }
          item.refresh();
          changed(f.key);
        });
      }
      function showV(v) { return v === null ? '' : nfPlain(dec).format(Number((v * mul).toFixed(dec + 2))); }
      /* Wert, den „Auto“ gerade bedeutet (aus dem Schema oder aus der gewählten Vorsichtsstufe) */
      function autoValue() {
        var av = toNum(f.auto_value);
        if (av !== null) return av;
        var ld = LEVEL_DEFAULTS[f.key];
        if (!ld) return null;
        var lv = Object.prototype.hasOwnProperty.call(val, 'CAUTION_LEVEL') ? val.CAUTION_LEVEL : env().CAUTION_LEVEL;
        var i = LEVEL_IDX[str(lv)];
        return ld[i == null ? 1 : i];
      }
      function stepBy(dir) {
        var cur = val[f.key];
        if (cur === null) cur = toNum(f.default) !== null ? toNum(f.default) : (min !== null ? min : 0);
        var n = Number(((cur * mul) + dir * dispStep).toFixed(dec + 2)) / mul;
        if (min !== null) n = Math.max(min, n);
        if (max !== null) n = Math.min(max, n);
        val[f.key] = Number(n.toFixed(dec + (pct ? 2 : 0) + 2));
        item.badInput = false;
        item.refresh();
        changed(f.key);
      }
      minus.addEventListener('click', function () { stepBy(-1); });
      plus.addEventListener('click', function () { stepBy(1); });
      inp.addEventListener('input', function () {
        var raw = inp.value.trim();
        if (raw === '') {
          item.badInput = !nullable;
          if (nullable) val[f.key] = null;
        } else {
          var n = parseInputNum(raw);
          item.badInput = n === null;
          if (n !== null) val[f.key] = Number((n / mul).toFixed(dec + 4));
        }
        box.classList.toggle('bad', !!item.badInput);
        if (auto) auto.setAttribute('aria-checked', val[f.key] === null ? 'true' : 'false');
        changed(f.key);
      });
      inp.addEventListener('blur', function () { if (!item.badInput) inp.value = showV(val[f.key]); });
      inp.addEventListener('keydown', function (e) {
        if (e.key === 'ArrowUp') { e.preventDefault(); stepBy(1); }
        else if (e.key === 'ArrowDown') { e.preventDefault(); stepBy(-1); }
      });
      item.refresh = function () {
        var v = val[f.key];
        var isAuto = nullable && v === null;
        if (document.activeElement !== inp || isAuto) inp.value = showV(v);
        var av = isAuto ? autoValue() : null;
        inp.placeholder = isAuto ? (av !== null ? showV(av) : 'Auto') : '';
        inp.title = isAuto ? (av !== null ? autoLabel + ': derzeit ' + showV(av) + (unit ? ' ' + unit : '') : autoLabel) : '';
        inp.disabled = !!item.disabled || isAuto;
        minus.disabled = plus.disabled = !!item.disabled || isAuto;
        box.classList.toggle('bad', !!item.badInput);
        if (auto) {
          auto.setAttribute('aria-checked', isAuto ? 'true' : 'false');
          auto.disabled = !!item.disabled;
        }
      };
      box.appendChild(minus);
      box.appendChild(inp);
      box.appendChild(plus);
      c.appendChild(box);
      if (unit) c.appendChild(mk('span', 'unit', esc(unit)));
      if (auto) c.appendChild(auto);
      var rng = '';
      if (min !== null && max !== null) rng = nfPlain(dec).format(min * mul) + ' – ' + nfPlain(dec).format(max * mul);
      else if (min !== null) rng = 'ab ' + nfPlain(dec).format(min * mul);
      else if (max !== null) rng = 'bis ' + nfPlain(dec).format(max * mul);
      if (rng) c.appendChild(mk('span', 'range-hint', 'Bereich ' + esc(rng) + (unit ? ' ' + esc(unit) : '')));
      item.validate = function () {
        if (item.disabled) return '';
        if (item.badInput) return 'Bitte eine gültige Zahl eingeben' + (nullable ? ' (oder „' + autoLabel + '“ wählen).' : '.');
        var v = val[f.key];
        if (v === null) return nullable ? '' : 'Bitte einen Wert eingeben.';
        if (min !== null && v < min - 1e-9) return 'Der Wert muss mindestens ' + nfPlain(dec).format(min * mul) + (unit ? ' ' + unit : '') + ' sein.';
        if (max !== null && v > max + 1e-9) return 'Der Wert darf höchstens ' + nfPlain(dec).format(max * mul) + (unit ? ' ' + unit : '') + ' sein.';
        return '';
      };
    }

    function updWarn(item) {
      if (!item.warnEl) return;
      var f = item.f, v = val[f.key], mul = isPercent(f) ? 100 : 1;
      var pv = isNum(v) ? v * mul : null;
      var on = pv !== null && pv > item.warnAt + 1e-9 && !item.disabled && !item.badInput;
      if (on) {
        var amt = /%/.test(str(f.unit)) || isPercent(f) ? moneyAt(pv) : null;
        var html = f.warning ? esc(f.warning)
          : '<b>Sehr riskant:</b> Über ' + esc(pctTxt(item.warnAt)) + ' je Trade können schon wenige Verluste in Folge einen großen Teil des Kontos kosten.';
        if (amt) html += ' Bei ' + esc(pctTxt(pv)) + ' kostet ein einziger Stop-Loss bis zu <b>' + esc(amt) + '</b>.';
        if (item.warnEl._html !== html) { item.warnEl.innerHTML = html; item.warnEl._html = html; }
      }
      if (item.warnEl.hidden === on) item.warnEl.hidden = !on;
    }
    function validateField(key) {
      var item = ctl[key];
      try { updWarn(item); } catch (err) { /* Hinweis darf nie stören */ }
      var e = item.validate ? item.validate() : '';
      item.err.textContent = e;
      item.err.hidden = !e;
      item.row.classList.toggle('invalid', !!e);
      return e;
    }
    function lotModeKey() { return ctl.lot_mode ? 'lot_mode' : ctl.LOT_MODE ? 'LOT_MODE' : null; }
    /* Bedingung {key, value} oder {KEY: wert}; value darf Liste sein */
    function condOk(cond) {
      cond = obj(cond);
      var pairs = [];
      if (typeof cond.key === 'string' && Object.prototype.hasOwnProperty.call(cond, 'value')) pairs.push([cond.key, cond.value]);
      else Object.keys(cond).forEach(function (k) { pairs.push([k, cond[k]]); });
      return pairs.every(function (p) {
        if (!Object.prototype.hasOwnProperty.call(val, p[0])) return true;
        var have = val[p[0]], want = p[1];
        if (Array.isArray(want)) return want.map(String).indexOf(String(have)) >= 0;
        if (typeof want === 'boolean') return !!have === want;
        return String(want) === String(have);
      });
    }
    var anyShowIf = fields.some(function (f) { return f.show_if || f.visible_if; });
    function refreshDeps() {
      var lk = lotModeKey();
      fields.forEach(function (f) {
        var hide = false, dis = false;
        if (f.show_if || f.visible_if) hide = !condOk(f.show_if || f.visible_if);
        else if (!anyShowIf && lk && (f.key === 'LOT_FIXED' || f.key === 'LOT_SIZE')) dis = String(val[lk]).toLowerCase() === 'max';
        else if (!anyShowIf && lk && f.key === 'MARGIN_USAGE') dis = String(val[lk]).toLowerCase() !== 'max';
        if (f.enabled_if || f.depends || f.depends_on) dis = dis || !condOk(f.enabled_if || f.depends || f.depends_on);
        dis = dis || hide;
        var item = ctl[f.key];
        if (item.row.hidden !== hide) item.row.hidden = hide;
        if (item.disabled !== dis) { item.disabled = dis; item.row.classList.toggle('disabled', dis && !hide); item.refresh(); validateField(f.key); }
      });
    }
    function updateMarks() {
      groups.forEach(function (g, gi) {
        var dirty = false, bad = false;
        byGroup[g].forEach(function (f) {
          if (!same(val[f.key], orig[f.key])) dirty = true;
          if (!ctl[f.key].row.hidden && ctl[f.key].row.classList.contains('invalid')) bad = true;
        });
        var mark = navBtns[gi].querySelector('.mark');
        mark.className = 'mark' + (bad ? ' err' : dirty ? ' dirty' : '');
        navBtns[gi].title = bad ? 'Bitte Eingaben prüfen' : dirty ? 'Geändert' : '';
      });
    }
    function refreshAll() {
      fields.forEach(function (f) { ctl[f.key].refresh(); });
      refreshDeps();
      fields.forEach(function (f) { validateField(f.key); });
      updateNote();
      updateMarks();
    }
    function envChanged() {
      return fields.some(function (f) { return fieldScope(f) === 'env' && !same(val[f.key], orig[f.key]); });
    }
    function updateNote(errText) {
      var html = '';
      if (errText) html += '<div class="err">' + esc(errText) + '</div>';
      var st = snap().status;
      if (envChanged() && (st === 'RUNNING' || st === 'PAUSED' || st === 'HALTED' || st === 'STARTING')) {
        html += '<div class="note">Beim Speichern startet der Bot mit den neuen Einstellungen neu. Offene Positionen bleiben durch Stop-Loss und Take-Profit geschützt und werden übernommen.</div>';
      }
      if (msg._html !== html) { msg.innerHTML = html; msg._html = html; }
    }
    function outVal(f, v) {
      if (f.type === 'number') return v === null ? null : Number(v);
      if (f.type === 'multi') return arr(v).slice();
      if (f.type === 'bool') return !!v;
      return v == null ? '' : String(v);
    }
    var saving = false;
    async function save() {
      if (saving) return;
      var bad = null;
      fields.forEach(function (f) { if (validateField(f.key) && !bad) bad = ctl[f.key]; });
      updateMarks();
      if (bad) {
        updateNote('Bitte die markierten Felder korrigieren.');
        var gi = groups.indexOf(bad.f.group);
        if (gi >= 0 && gi !== active) setActive(gi);
        bad.row.scrollIntoView({ block: 'center' });
        Sound.play('error');
        return;
      }
      var patch = {}, n = 0;
      fields.forEach(function (f) {
        if (!same(val[f.key], orig[f.key])) {
          var sc = fieldScope(f);
          patch[sc] = patch[sc] || {};
          patch[sc][f.key] = outVal(f, val[f.key]);
          n++;
        }
      });
      if (!n) {
        S.preview = null;
        applyPrefs();
        modal.close(false);
        toast('Einstellungen', 'Keine Änderungen.', '', 2500);
        return;
      }
      /* Hoher Einsatz (> 10 %) → gleiche Rückfrage wie in der Steuerung */
      var riskKeys = [['RISK_PER_TRADE_PCT', 'Einsatz je Trade (Standard)', null],
        ['AUTO_RISK_MAX_PCT', 'Obergrenze für den Auto-Einsatz', 'Darf der Bot den Einsatz selbst bis auf ' ]];
      for (var ri = 0; ri < riskKeys.length; ri++) {
        var rk = riskKeys[ri][0];
        if (!patch.env || !Object.prototype.hasOwnProperty.call(patch.env, rk) || !ctl[rk]) continue;
        var rf = ctl[rk].f, rmul = isPercent(rf) ? 100 : 1;
        var nv = toNum(patch.env[rk]), ov = toNum(orig[rk]);
        if (nv === null || nv * rmul <= RISK_WARN || (ov !== null && nv <= ov)) continue;
        if (rk === 'AUTO_RISK_MAX_PCT' && Object.prototype.hasOwnProperty.call(val, 'AUTO_RISK') && !val.AUTO_RISK) continue;
        var pv0 = nv * rmul;
        var okR = await confirmRisk(pv0, {
          title: 'Hoher Einsatz',
          lead: riskKeys[ri][2] ? esc(riskKeys[ri][2]) + esc(pctTxt(pv0)) + ' erhöhen dürfen?' : esc(riskKeys[ri][1]) + ' auf ' + esc(pctTxt(pv0)) + ' setzen?',
          okLabel: 'Ja, ' + pctTxt(pv0)
        });
        if (!okR) return;
      }
      if (patch.app && patch.app.lid_mode === true) {
        var ok = await confirmBox({
          title: 'Deckel-Modus', icon: 'moon', kind: 'warn',
          html: '<p><b>Weiterlaufen bei zugeklapptem Deckel einschalten?</b></p>' +
            '<p class="dim">macOS fragt gleich nach deinem Admin-Passwort. Bitte nur mit angeschlossenem Netzteil ' +
            'und auf einer harten, freien Fläche betreiben (Wärme!). Ausschalten jederzeit hier in den Einstellungen.</p>',
          okLabel: 'Einschalten'
        });
        if (!ok) return;
      }
      saving = true;
      bSave.disabled = true;
      bSave.textContent = 'Speichere …';
      updateNote();
      try {
        var r = await post('/api/settings', patch);
        if (r.settings) S.settings = normSettings(r.settings);
        else {
          Object.keys(patch).forEach(function (sc) { S.settings[sc] = Object.assign({}, S.settings[sc], patch[sc]); });
        }
        if (S.snap && S.snap.app && patch.app) Object.assign(S.snap.app, patch.app);
        S.preview = null;
        applyPrefs();
        modal.close(true);
        toast('Gespeichert', r.message || 'Einstellungen gespeichert.', 'up', 6000);
        Sound.play('info');
        render();
      } catch (e) {
        updateNote(e.message || 'Speichern fehlgeschlagen.');
        Sound.play('error');
      } finally {
        saving = false;
        bSave.disabled = false;
        bSave.textContent = 'Speichern';
      }
    }
  }

  /* ───────────────────────── Rendering ───────────────────────── */
  var renderQueued = false;
  function requestRender() {
    if (renderQueued) return;
    renderQueued = true;
    requestAnimationFrame(function () { renderQueued = false; render(); });
  }

  function render() {
    applyPrefs();
    renderHeader();
    renderNotice();
    renderQuote();
    renderAccount();
    renderControls();
    renderGuard();
    try { renderLearn(); } catch (err) { /* Anzeige darf nie stören */ }
    renderPositions();
    renderJournal();
    renderNews();
    renderSignal();
    renderLogStat();
    updateTitle();
    scheduleChart();
  }

  function renderHeader() {
    var s = snap(), st = s.status;
    setText('h-symbol', fmtSymbol(s.symbol));
    setText('q-sym', fmtSymbol(s.symbol));
    var meta;
    if (!S.connected) meta = S.quitting ? ['Beendet', 'st-off'] : [S.everConnected ? 'Offline' : 'Verbinde …', S.everConnected ? 'st-err' : 'st-off'];
    else if (st === 'HALTED' && /tagesziel/i.test(str(s.halted_reason))) meta = ['Tagesziel erreicht', 'st-pause'];
    else meta = STATUS[st] || [st ? String(st) : 'Warte …', 'st-wait'];
    var stale = S.connected && S.lastState && Date.now() - S.lastState > 5000;
    var pill = $('h-status');
    setCls(pill, 'pill ' + meta[1]);
    setHTML('h-status-txt', esc(meta[0]) + (stale ? ' <span class="stale">· verzögert</span>' : ''));
    pill.title = (s.status_text || '') + (stale ? '\nSeit einigen Sekunden keine neuen Daten vom Bot.' : '');

    var sess = s.session;
    var sh = '—';
    if (sess && (sess.label || sess.key)) {
      sh = esc(String(sess.label || sess.key));
      if (sess.trade === false) sh += ' <span class="notrade">· kein Handel</span>';
    }
    setHTML('h-session', sh);

    /* Deckel-Modus (systemweit kein Ruhezustand) immer sichtbar machen; sonst kleines „Wach“ (caffeinate) */
    var app = obj(s.app), lid = $('h-lid');
    var lidOn = S.connected && app.lid_mode === true;
    var awake = S.connected && !lidOn && app.keep_awake_active === true;
    lid.hidden = !(lidOn || awake);
    setHTML(lid, lidOn ? icon('moon') + 'Deckel-Modus' : icon('sun'));
    setCls(lid, 'badge ' + (lidOn ? 'lid' : 'awake'));
    lid.title = lidOn ? 'Deckel-Modus aktiv: Der Mac schläft auch zugeklappt nicht ein – auch nach dem Beenden ' +
      'der App. Nur mit Netzteil verwenden! Ausschalten: Einstellungen → App & Mac.'
      : 'Mac bleibt wach, solange der Bot läuft (bei offenem Deckel).';

    var acc = s.account;
    var mode = acc && acc.mode ? String(acc.mode).toUpperCase() : '';
    var badge = $('h-mode');
    setText(badge, mode === 'DEMO' ? 'DEMO' : mode === 'REAL' || mode === 'LIVE' ? 'ECHTGELD' : mode || (S.connected ? 'KEIN KONTO' : '—'));
    setCls(badge, 'badge' + (mode === 'DEMO' ? ' demo' : mode === 'REAL' || mode === 'LIVE' ? ' real' : ''));
    badge.title = mode === 'DEMO' ? 'Demo-Konto (Spielgeld)' : mode === 'REAL' || mode === 'LIVE' ? 'Achtung: Echtgeld-Konto!' : 'Kontoart';
  }

  function renderNotice() {
    var t = noticeText();
    var on = !!t && t !== S.noticeAcked && S.connected;
    show('notice', on);
    if (on) setText('notice-text', t);
  }

  var lastBid = null, lastAsk = null;
  function tickDir(box, v, last) {
    if (!isNum(v)) { box.classList.remove('dir-up', 'dir-down'); return; }
    if (!isNum(last) || v === last) return;
    var up = v > last;
    box.classList.toggle('dir-up', up);
    box.classList.toggle('dir-down', !up);
  }
  function windowFirstPrice() {
    var pts = arr(S.hist.prices);
    for (var i = 0; i < pts.length; i++) if (Array.isArray(pts[i]) && isNum(pts[i][1])) return pts[i][1];
    return null;
  }
  function renderQuote() {
    var s = snap(), tk = s.tick, d = digits(), m = s.market;
    var bid = tk && isNum(tk.bid) ? tk.bid : null, ask = tk && isNum(tk.ask) ? tk.ask : null;
    setText('q-bid', fmt(bid, d));
    setText('q-ask', fmt(ask, d));
    tickDir($('q-bid-box'), bid, lastBid);
    tickDir($('q-ask-box'), ask, lastAsk);
    lastBid = bid;
    lastAsk = ask;
    var mid = bid !== null && ask !== null ? (bid + ask) / 2 : null;
    var live = S.connected && mid !== null && ['RUNNING', 'PAUSED', 'HALTED'].indexOf(s.status) >= 0;
    var midEl = $('q-mid');
    var lastP = null;
    if (mid === null) { var hp = validPts(S.hist.prices); if (hp.length) lastP = hp[hp.length - 1]; }
    setText(midEl, mid !== null ? fmt(mid, d) : lastP ? fmt(lastP[1], d) : '–');
    toggle(midEl, 'none', mid === null && !lastP);
    toggle(midEl, 'stale', !live);
    midEl.title = !live && lastP ? 'Letzter bekannter Kurs – keine Live-Kurse' : '';
    var sp = tk ? toNum(tk.spread_pts) : null;
    if (sp === null && bid !== null && ask !== null) sp = (ask - bid) * Math.pow(10, d);
    var spEl = $('q-spread');
    setText(spEl, sp === null ? '—' : fmt(sp, 0));
    var spMean = m ? toNum(m.spread_mean_pts) : null;
    var maxSp = toNum(env().MAX_SPREAD_POINTS);
    toggle(spEl, 'wide', sp !== null && ((spMean !== null && sp > spMean * 1.6) || (maxSp !== null && sp > maxSp)));
    var first = windowFirstPrice();
    var chg = mid !== null && first !== null ? mid - first : null;
    var chEl = $('q-chg');
    if (chg !== null) setText(chEl, fmtSigned(chg, d) + ' (' + fmtSigned(chg / first * 100, 2) + ' %)');
    else if (lastP) { var lpd = new Date(lastP[0] * 1000); setText(chEl, 'Stand ' + pad2(lpd.getHours()) + ':' + pad2(lpd.getMinutes())); }
    else setText(chEl, '');
    signCls(chEl, chg);
    var age = tk ? toNum(tk.age_ms) : null;
    var st = obj(s.stats), tr = $('q-title-r');
    if (live && age !== null && age > 3000) {
      setHTML(tr, '<span class="warn">Kurs ' + esc(age >= 10000 ? fmt(age / 1000, 0) + ' s' : fmt(age / 1000, 1) + ' s') + ' alt</span>');
      tr.title = 'Seit einigen Sekunden kein neuer Kurs vom Broker.';
    } else {
      setHTML(tr, live && isNum(st.tick_rate) && st.tick_rate > 0 ? esc(fmt(st.tick_rate, 1)) + ' Ticks/s' : '');
      tr.title = age !== null ? 'Letzter Kurs vor ' + fmt(age, 0) + ' ms' : '';
    }
  }

  function renderAccount() {
    var s = snap(), a = s.account || null, st = obj(s.stats), cur = curSfx();
    setHTML('a-equity', a && isNum(a.equity) ? esc(fmt(a.equity, 2)) + (cur ? '<span class="cur">' + esc(cur.trim()) + '</span>' : '') : '–');
    toggle('a-equity', 'none', !(a && isNum(a.equity)));
    var today = toNum(st.today);
    var tEl = $('a-today');
    setText(tEl, today === null ? '–' : fmtSigned(today, 2) + cur);
    toggle(tEl, 'none', today === null);
    signCls(tEl, today);
    setText('a-balance', a ? fmt(a.balance, 2) + cur : '—');
    var fl = a ? toNum(a.profit) : null;
    setText('a-float', fl === null ? '—' : fmtSigned(fl, 2) + cur);
    signCls('a-float', fl);
    setText('a-margin', a ? fmt(a.margin_free, 2) + cur : '—');
    var g = objOrNull(s.guard);
    var tr = $('a-title-r');
    if (a && (a.login || a.server)) {
      setText(tr, (a.login ? '#' + a.login : '') + (isNum(a.leverage) ? ' · 1:' + a.leverage : ''));
      tr.title = (a.server || '') + (a.login ? ' – Konto ' + a.login : '');
    } else { setText(tr, currency() || ''); tr.title = ''; }

    var e = env();
    var target = toNum(e.DAILY_PROFIT_TARGET);
    var bar = $('a-goal-bar');
    if (target !== null && target > 0) {
      show('a-goal', true);
      setText('a-goal-lbl', 'Tagesziel');
      bar.parentNode.className = 'bar' + ((today || 0) >= target ? ' good' : '');
      bar.style.width = clamp((today || 0) / target * 100, 0, 100) + '%';
      var tg = Math.max(0, today || 0);
      setText('a-goal-val', fmt(tg, 2) + ' / ' + fmt(target, target % 1 ? 2 : 0) + cur);
    } else show('a-goal', false);
  }

  /* ───── Einsatz je Trade (gilt für die Bot-Sitzung, nach Stop wieder 1 %) ─────
     Presets 0,5–10 % oder eigener Wert bis 100 %. Ab > 10 % Rückfrage, ab 50 % zusätzlich „Ja“ eintippen.
     Läuft der Bot → sofort POST /api/bot/risk; sonst gilt die Wahl beim nächsten Start (risk_pct). */
  var RISK_MIN = 0.1, RISK_MAX = 100, RISK_WARN = 10, RISK_TYPE = 50, RISK_DEFAULT = 1;
  function pctNum(v) {
    return new Intl.NumberFormat('de-DE', { maximumFractionDigits: 2, useGrouping: false }).format(v);
  }
  function pctTxt(v) { return pctNum(v) + ' %'; }
  var lastEquity = null;
  function equityNow() {
    var a = snap().account;
    var e = a ? toNum(a.equity) : null;
    if (e === null && a) e = toNum(a.balance);
    if (e !== null && e > 0) lastEquity = e;
    return lastEquity;
  }
  function moneyAt(pct) {
    var eq = equityNow();
    return eq !== null && isNum(pct) ? fmt(eq * pct / 100, 2) + (curSfx() || ' €') : null;
  }
  /* Auto-Einsatz: aus dem Schutz-Block, sonst aus den Einstellungen (Bot gestoppt) */
  function autoRiskInfo() {
    var g = objOrNull(snap().guard), ar = g ? objOrNull(g.auto_risk) : null;
    if (ar) return { enabled: ar.enabled !== false && ar.enabled !== 0, max: toNum(ar.max_pct), last: toNum(ar.last_pct), reason: str(ar.last_reason), live: true };
    var e = env();
    if (!Object.prototype.hasOwnProperty.call(e, 'AUTO_RISK') && !Object.prototype.hasOwnProperty.call(e, 'AUTO_RISK_MAX_PCT')) return null;
    return { enabled: e.AUTO_RISK === undefined ? true : toBool(e.AUTO_RISK), max: toNum(e.AUTO_RISK_MAX_PCT), last: null, reason: '', live: false };
  }
  /* Was nach n Verlusten in Folge vom Kapital übrig bliebe – ehrliche Einordnung für die Rückfrage */
  function streakText(v) {
    if (v >= 99.995) return 'Schon <b>ein einziger Verlust</b> kann das gesamte Kapital kosten.';
    var left = Math.pow(1 - v / 100, 3) * 100;
    return 'Nach 3 Verlusten in Folge blieben nur noch ca. <b>' + esc(fmt(left, left < 10 ? 1 : 0)) + ' %</b> deines Kapitals übrig.';
  }
  /* Rückfrage für hohen Einsatz → Promise<boolean>. o: {what, title, okLabel, lead} */
  function confirmRisk(v, o) {
    o = o || {};
    if (!(v > RISK_WARN)) return Promise.resolve(true);
    var g = objOrNull(snap().guard), cap = g ? str(g.risk_cap_note).trim() : '';
    var amt = moneyAt(v);
    var html = '<p><b>' + (o.lead || esc(o.what || 'Einsatz je Trade') + ' auf ' + esc(pctTxt(v)) + ' setzen?') + '</b></p>' +
      '<p>Ein einziger Stop-Loss kann bis zu <b>' + (amt ? esc(amt) : esc(pctTxt(v)) + ' deines Kapitals') + '</b> kosten' +
      (amt ? ' (' + esc(pctTxt(v)) + ' deines Kapitals)' : '') + '.</p>' +
      '<p class="dim">' + streakText(v) + ' Gewinne sind nie garantiert – auch eine gute Trefferquote schützt nicht vor Verlustserien.</p>' +
      (cap ? '<div class="callout">' + esc(cap.replace(/\.\s*$/, '')) + '.</div>' : '');
    var title = o.title || 'Hoher Einsatz';
    var okLabel = o.okLabel || 'Ja, ' + pctTxt(v) + ' setzen';
    if (v < RISK_TYPE) {
      return confirmBox({ title: title, icon: 'alert', kind: 'warn', html: html, okLabel: okLabel, okCls: 'danger', focusCancel: true });
    }
    return new Promise(function (resolve) {
      var done = false;
      function fin(r) { if (!done) { done = true; resolve(!!r); } }
      var body = mk('div', 'confirm-head', '<div class="confirm-icon">' + icon('alert') + '</div><div class="confirm-text">' + html +
        '<label class="type-ok"><span>Sehr hoher Einsatz – zur Bestätigung <b>Ja</b> eintippen:</span>' +
        '<input type="text" class="inp" autocomplete="off" spellcheck="false" maxlength="8" data-autofocus aria-label="Zur Bestätigung Ja eintippen"></label></div>');
      var inp = body.querySelector('input');
      function ok() { return /^ja$/i.test(inp.value.trim()); }
      var okAct = { label: okLabel, cls: 'danger', onClick: function (m) { if (ok()) m.close(true); } };
      var api = openModal({
        name: 'confirm', cls: 'confirm danger', title: title, body: body,
        actions: [{ label: 'Abbrechen', value: false }, okAct],
        onClose: fin
      });
      function upd() { okAct.el.disabled = !ok(); }
      inp.addEventListener('input', upd);
      inp.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { e.preventDefault(); if (ok()) api.close(true); }
      });
      upd();
    });
  }

  var riskPick = (function () {
    var pending = null, sending = false, lastSt = null, errTimer = null, skipBlur = false;
    var box = $('risk-pick'), inp = $('risk-inp'), custom = $('risk-custom'), errEl = $('risk-err');
    function isLive(st) { return st === 'RUNNING' || st === 'PAUSED' || st === 'STARTING' || st === 'HALTED'; }
    function serverValue() {
      var s = snap(), v = toNum(s.session_risk_pct);
      if (v === null && isLive(s.status)) { var g = objOrNull(s.guard); v = g ? toNum(g.risk_pct) : null; }
      return v !== null && v > 0 ? v : RISK_DEFAULT;
    }
    function current() { return pending !== null ? pending : serverValue(); }
    function isPreset(v) {
      return Array.prototype.some.call(box.querySelectorAll('[data-risk]'), function (b) { return Math.abs(Number(b.getAttribute('data-risk')) - v) < 1e-9; });
    }
    function showErr(t) {
      setText(errEl, t);
      show(errEl, !!t);
      if (errTimer) clearTimeout(errTimer);
      errTimer = t ? setTimeout(function () { show(errEl, false); }, 6000) : null;
    }
    function render() {
      if (!box) return;
      var s = snap(), st = s.status;
      /* Nach Stop zeigt die Auswahl wieder den Server-Wert (1 %) */
      if (lastSt !== null && isLive(lastSt) && !isLive(st) && st) pending = null;
      lastSt = st || lastSt;
      if (pending !== null && !sending && isLive(st) && Math.abs(serverValue() - pending) < 1e-9) pending = null;
      var v = current();
      box.querySelectorAll('[data-risk]').forEach(function (b) {
        b.classList.toggle('on', Math.abs(Number(b.getAttribute('data-risk')) - v) < 1e-9);
        b.setAttribute('aria-pressed', b.classList.contains('on') ? 'true' : 'false');
      });
      var preset = isPreset(v);
      custom.classList.toggle('on', !preset);
      if (document.activeElement !== inp) {
        var want = preset ? '' : pctNum(v);
        if (inp.value !== want) inp.value = want;
        inp.classList.remove('bad');
      }
      box.classList.toggle('busy', sending);
      box.classList.toggle('hot', v > RISK_WARN);
      box.classList.toggle('extreme', v >= RISK_TYPE);
      var amt = moneyAt(v);
      setText('risk-eur', amt ? '≈ ' + amt + ' pro Trade' : pctTxt(v) + ' vom Kapital');
      /* Hinweiszeile */
      var lm = lotModeOf((objOrNull(s.guard) || {}).lot_mode || s.lot_mode || env().lot_mode);
      var ar = autoRiskInfo();
      var note, noteTip = 'So viel deines Kapitals kostet ein Stop-Loss höchstens. Nach „Stop“ gilt wieder 1 %.';
      var later = pending !== null && !isLive(st) && Math.abs(pending - serverValue()) > 1e-9;
      if (lm === 'fix' || lm === 'max') {
        note = 'Positionsgröße steht auf <b>' + (lm === 'fix' ? 'Feste Lot-Größe' : 'Maximale Margin') + '</b> – der Einsatz wirkt erst mit „Risiko pro Trade“ (Einstellungen → Risiko &amp; Geld).';
      } else if (ar && ar.enabled && ar.max !== null && ar.max > v + 1e-9) {
        note = (later ? 'Gilt ab <b>Start</b>' : 'Basis') + ' · Bot darf bis <b>' + esc(pctTxt(ar.max)) + '</b> erhöhen · nach <b>Stop</b> 1 %';
        noteTip = 'Basis-Einsatz: so viel deines Kapitals kostet ein Stop-Loss. Hat sich eine Methode im Schattenhandel nachweislich bewährt, ' +
          'darf der Bot den Einsatz selbst bis ' + pctTxt(ar.max) + ' erhöhen (Einstellungen → Risiko & Geld). Keine Garantie. Nach „Stop“ gilt wieder 1 %.';
      } else if (later) {
        note = 'Gilt ab dem nächsten <b>Start</b> · nach <b>Stop</b> wieder 1 %';
      } else {
        note = 'So viel deines Kapitals kostet ein Stop-Loss höchstens. Nach <b>Stop</b> wieder 1 %.';
      }
      setHTML('risk-note', note);
      $('risk-note').title = noteTip;
      /* Margin-Deckel (vom Bot geschätzt) */
      var g = objOrNull(s.guard), cap = g ? str(g.risk_cap_note).trim() : '';
      var capEl = $('risk-cap');
      if (cap) {
        var capV = g ? toNum(g.risk_cap_pct) : null;
        if (capV === null) { var m = /ca\.?\s*([\d.,]+)\s*%/i.exec(cap); capV = m ? parseInputNum(m[1]) : null; }
        var over = capV !== null && v > capV + 1e-9;
        setHTML(capEl, icon('info') + '<span>' + esc(cap) + (over ? ' – höhere Werte werden gekürzt.' : '') + '</span>');
        setCls(capEl, 'risk-cap' + (over ? ' over' : ''));
        capEl.title = 'Schätzung des Bots aus freier Margin, Margin-Einsatz und typischem Stop-Loss (1,2 ATR).';
      }
      show(capEl, !!cap);
      $('risk-eur').title = (amt ? 'So viel kostet ein Stop-Loss bei ' + pctTxt(v) + ' Einsatz höchstens (aus der aktuellen Equity).' : '') +
        (cap ? (amt ? '\n' : '') + cap : '');
    }
    async function choose(v) {
      v = Math.round(v * 100) / 100;
      if (!isFinite(v) || v < RISK_MIN - 1e-9 || v > RISK_MAX + 1e-9) { showErr('Bitte einen Wert von 0,1 bis 100 % eingeben.'); return false; }
      showErr('');
      if (sending) return false;
      if (Math.abs(v - current()) < 1e-9) { render(); return true; }
      if (v > RISK_WARN && !(await confirmRisk(v))) { render(); return false; }
      var st = snap().status;
      pending = v;
      if (!isLive(st)) { render(); return true; }
      sending = true;
      render();
      try {
        var r = await post('/api/bot/risk', { pct: v });
        if (r && r.message) toast('Einsatz', r.message, v > RISK_WARN ? 'warn' : 'up', 3500);
        var sv = r ? toNum(r.session_risk_pct) : null;
        if (S.snap && sv !== null) S.snap.session_risk_pct = sv;
        if (sv === null) pending = v; else pending = null;
      } catch (e) {
        pending = null;
        toast('Einsatz', (e && e.message) || 'Konnte nicht gesetzt werden.', 'down', 7000);
        Sound.play('error');
      } finally { sending = false; render(); }
      return true;
    }
    function commitInput() {
      var raw = inp.value.trim();
      if (raw === '') { render(); return; }
      var n = parseInputNum(raw.replace(/%$/, '').trim());
      if (n === null) { inp.classList.add('bad'); showErr('Bitte eine Zahl von 0,1 bis 100 eingeben (z. B. 2,5).'); return; }
      inp.classList.remove('bad');
      /* Feld verlassen, ohne dass „blur“ ein zweites Mal übernimmt – danach zeigt es wieder den gültigen Wert */
      skipBlur = true;
      try { inp.blur(); } finally { skipBlur = false; }
      choose(n);
    }
    if (box) {
      box.addEventListener('click', function (e) {
        var b = e.target.closest ? e.target.closest('[data-risk]') : null;
        if (b) choose(Number(b.getAttribute('data-risk')));
      });
      /* Beim Hineinklicken alles markieren, damit ein neuer Wert den alten ersetzt */
      var selOnUp = false;
      inp.addEventListener('focus', function () { selOnUp = true; try { inp.select(); } catch (e) { /* egal */ } });
      inp.addEventListener('mouseup', function (e) { if (selOnUp) { selOnUp = false; e.preventDefault(); } });
      inp.addEventListener('keydown', function () { selOnUp = false; });
      inp.addEventListener('input', function () {
        var raw = inp.value.trim().replace(/%$/, '').trim(), n = raw === '' ? null : parseInputNum(raw);
        inp.classList.toggle('bad', raw !== '' && (n === null || n < RISK_MIN - 1e-9 || n > RISK_MAX + 1e-9));
      });
      inp.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { e.preventDefault(); commitInput(); }
        else if (e.key === 'Escape') { e.preventDefault(); showErr(''); inp.value = ''; inp.blur(); render(); }
      });
      inp.addEventListener('blur', function () {
        /* Fensterwechsel ist kein „Übernehmen“ */
        if (skipBlur || !document.hasFocus() || topModal()) return;
        var raw = inp.value.trim(), v = current();
        var same0 = raw === '' || (!isPreset(v) && raw === pctNum(v));
        if (same0) { render(); return; }
        commitInput();
      });
    }
    return {
      value: function () { return current(); },
      render: render
    };
  })();

  function renderControls() {
    try { riskPick.render(); } catch (e) { /* Anzeige darf nie stören */ }
    var s = snap(), c = caps();
    document.querySelectorAll('[data-act]').forEach(function (b) {
      if (b.closest('.menu') || b.closest('.modal')) return;
      var act = b.getAttribute('data-act');
      if (act in c) b.disabled = !c[act];
    });
    var p = isPaused();
    setText('k-pause-lbl', p ? 'Weiter' : 'Pause');
    var use = $('k-pause-use');
    if (use && use.getAttribute('href') !== (p ? '#i-play' : '#i-pause')) use.setAttribute('href', p ? '#i-play' : '#i-pause');
    toggle('k-pause', 'go', p && c.pause);
    var startBtn = document.querySelector('#p-control [data-act="start"]');
    if (startBtn) startBtn.classList.toggle('go', !!c.start);

    var txt = s.status_text || (S.connected ? (S.snap ? '' : 'Lade Daten …') : 'Keine Verbindung zum Bot-Server …');
    if (!txt && s.status) txt = (STATUS[s.status] || [s.status])[0];
    setText('c-status-text', txt);
    $('c-status').title = txt;
    var al = $('c-alert');
    var alert = '', cls = 'ctl-alert';
    if (s.error) alert = s.error;
    else if (s.halted_reason) { alert = s.halted_reason; if (/tagesziel/i.test(s.halted_reason)) cls += ' soft'; }
    else if (s.session && s.session.trade === false && s.status === 'RUNNING') { alert = 'Sitzung ohne Handel – der Bot wartet.'; cls += ' soft'; }
    show(al, !!alert);
    setText(al, alert);
    setCls(al, cls);
    al.title = alert;
    var parts = [];
    if (s.strategy) parts.push(STRATS[s.strategy] || String(s.strategy));
    if (s.backend) parts.push(BACKENDS[s.backend] || String(s.backend));
    setText('c-meta', parts.join(' · ') || '—');
  }

  function meter(id, cur, max, valTxt, mode) {
    var box = $(id);
    if (!box) return;
    var i = box.querySelector('.bar > i'), barEl = box.querySelector('.bar');
    var frac = isNum(cur) && isNum(max) && max > 0 ? clamp(cur / max, 0, 1) : 0;
    i.style.width = (frac * 100).toFixed(1) + '%';
    var cls = 'bar';
    if (mode === 'loss') cls += frac >= 1 ? ' full' : ' loss';
    else if (isNum(cur) && isNum(max) && max > 0 && cur >= max) cls += ' full';
    if (barEl.className !== cls) barEl.className = cls;
    setText(box.querySelector('.num'), valTxt);
  }
  function trendHTML(tf, t) {
    t = str(t).toUpperCase();
    var v = t === 'UP' ? '<span class="up" title="Aufwärtstrend">▲</span>' : t === 'DOWN' ? '<span class="down" title="Abwärtstrend">▼</span>'
      : t === 'FLAT' ? '<span class="dim" title="Seitwärts">→</span>' : '<span class="faint" title="noch keine Daten">–</span>';
    return '<span class="trend"><span class="tf">' + tf + '</span>' + v + '</span>';
  }
  /* Bot-Einsatz (zuletzt tatsächlich verwendet) und Obergrenze für den Auto-Einsatz */
  function shortRiskReason(t) {
    t = str(t).trim();
    var m = /^Einsatz\s+[\d.,]+\s*%\s*\((.+)\)\.?$/.exec(t);
    return m ? m[1] : t;
  }
  function renderAutoRows() {
    var ar = autoRiskInfo(), botRow = $('g-bot-row'), autoRow = $('g-auto-row');
    if (!ar) { show(botRow, false); show(autoRow, false); return; }
    /* Obergrenze */
    var mx = ar.max;
    var aTxt = !ar.enabled ? '<span class="dim txt">aus</span>'
      : mx === null ? '<span class="txt">an</span>'
        : '<span class="txt">bis</span> <span class="' + (mx > RISK_WARN ? 'warn' : '') + '">' + esc(pctTxt(mx)) + '</span>';
    setHTML('g-auto', aTxt);
    autoRow.title = ar.enabled
      ? 'Bei nachgewiesener Stärke im Schattenhandel (halbes Kelly) darf der Bot den Einsatz selbst erhöhen' + (mx !== null ? ' – höchstens bis ' + pctTxt(mx) : '') +
        '. Beruht auf vergangenen Ergebnissen, keine Garantie. Ändern: Einstellungen → Risiko & Geld.'
      : 'Der Bot verwendet immer den gewählten Einsatz je Trade. Einschalten: Einstellungen → Risiko & Geld.';
    show(autoRow, true);
    /* zuletzt verwendet (nur mit laufendem Bot) */
    if (!ar.live) { show(botRow, false); return; }
    var last = ar.last, why = shortRiskReason(ar.reason);
    var amt = last !== null ? moneyAt(last) : null;
    setHTML('g-bot', last === null ? '<span class="dim txt">—</span>'
      : '<span class="' + (last >= RISK_TYPE ? 'down' : last > RISK_WARN ? 'warn' : '') + '">' + esc(pctTxt(last)) + '</span>' +
        (amt ? ' <span class="dim">≈ ' + esc(amt) + '</span>' : ''));
    if (!why) why = last === null ? 'Noch kein automatischer Trade in dieser Sitzung.' : '';
    var wEl = $('g-bot-why');
    setText(wEl, why);
    wEl.title = str(ar.reason) || why;
    show(wEl, !!why);
    show(botRow, true);
  }

  function renderGuard() {
    try { renderAutoRows(); } catch (err) { /* Anzeige darf nie stören */ }
    var s = snap(), g = objOrNull(s.guard), e = env(), cur = curSfx();
    var lvKey = g ? str(g.caution) : str(e.CAUTION_LEVEL);
    var lvTxt = g && g.caution_label ? String(g.caution_label) : (CAUTION[lvKey] || (lvKey ? lvKey : '—'));
    var lvEl = $('g-level');
    setText(lvEl, lvTxt);
    setCls(lvEl, 'tag' + (lvKey === 'normal' || !g ? ' muted' : ''));
    show(lvEl, lvTxt !== '—');
    if (!g) {
      var rp0 = toNum(e.RISK_PER_TRADE_PCT), lm0 = lotModeOf(e.lot_mode), cd = CAUTION_DEFAULTS[lvKey] || null;
      setHTML('g-risk', lm0 === 'max' ? '<span class="down txt">Max. Margin – sehr riskant</span>'
        : lm0 === 'fix' ? '<span class="txt">Feste Lot-Größe</span>' : rp0 !== null ? esc(fmt(rp0, 1)) + ' %' : '—');
      var mh0 = toNum(e.MAX_TRADES_PER_HOUR), md0 = toNum(e.MAX_TRADES_PER_DAY), sp0 = toNum(e.LOSS_STREAK_PAUSE);
      if (mh0 === null && cd) mh0 = cd[0];
      if (md0 === null && cd) md0 = cd[1];
      if (sp0 === null && cd) sp0 = cd[2];
      meter('g-m-hour', null, mh0, '– / ' + (mh0 === null ? '—' : fmt(mh0, 0)));
      meter('g-m-day', null, md0, '– / ' + (md0 === null ? '—' : fmt(md0, 0)));
      var today0 = toNum(obj(s.stats).today), lim0 = toNum(e.DAILY_LOSS_LIMIT_PCT), abs0 = toNum(e.DAILY_LOSS_LIMIT);
      var loss0 = today0 !== null && today0 < 0 ? -today0 : today0 !== null ? 0 : null;
      if (lim0 !== null && lim0 > 0) meter('g-m-loss', null, null, 'Limit ' + fmt(lim0, lim0 % 1 ? 1 : 0) + ' %', 'loss');
      else if (abs0 !== null && abs0 > 0) meter('g-m-loss', loss0, abs0, (loss0 === null ? '–' : fmt(loss0, 2)) + ' / ' + fmt(abs0, 0) + cur, 'loss');
      else meter('g-m-loss', null, null, 'aus', 'loss');
      setHTML('g-streak', '–' + (sp0 !== null ? '<span class="dim"> / ' + esc(fmt(sp0, 0)) + '</span>' : ''));
      $('g-streak-tile').title = 'Verluste in Folge' + (sp0 !== null ? ' – ab ' + fmt(sp0, 0) + ' macht der Bot eine Pause.' : '');
      setHTML('g-trend', trendHTML('M5', null) + trendHTML('M15', null));
      show('g-block', false);
      var dec0 = $('g-decision');
      show(dec0, true);
      var runningNoGuard = ['RUNNING', 'PAUSED', 'HALTED', 'STARTING'].indexOf(s.status) >= 0;
      setHTML(dec0, !S.connected ? 'Keine Verbindung zum Bot.' : runningNoGuard ? 'Der Bot liefert (noch) keine Schutz-Werte.'
        : 'Grenzen laut Einstellungen – aktuelle Werte nach dem Start.');
      return;
    }
    /* Risiko je Trade */
    var lm = lotModeOf(g.lot_mode || s.lot_mode);
    var rp = toNum(g.risk_pct), re = toNum(g.risk_eur), rm = toNum(g.risk_mult);
    var risk;
    if (lm === 'max') risk = '<span class="down txt" title="Maximale Margin ist sehr riskant – empfohlen: Risiko pro Trade">Max. Margin – riskant</span>' +
      (re !== null ? ' <span class="down">≈ ' + esc(fmt(re, 2) + cur) + '</span>' : '');
    else if (lm === 'fix') risk = '<span class="txt">Feste Lot-Größe</span>' + (re !== null ? ' <span class="dim">≈ ' + esc(fmt(re, 2) + cur) + '</span>' : '');
    else risk = (rp !== null ? esc(fmt(rp, 1)) + ' %' : '—') + (re !== null ? ' <span class="dim">≈ ' + esc(fmt(re, 2) + cur) + '</span>' : '');
    if (rm !== null && rm < 0.999 && lm !== 'max') risk += rm <= 0 ? ' <span class="down txt">· gesperrt</span>' : ' <span class="warn">· ×' + esc(fmt(rm, 1)) + '</span>';
    setHTML('g-risk', risk);
    $('g-risk').title = rm !== null && rm < 0.999 ? 'Risiko wegen der Nachrichtenlage reduziert (Faktor ' + fmt(rm, 2) + ').' : '';
    /* Zähler */
    var th = toNum(g.trades_hour), mh = toNum(g.max_trades_hour), td = toNum(g.trades_today), md = toNum(g.max_trades_day);
    meter('g-m-hour', th, mh, (th === null ? '—' : fmt(th, 0)) + ' / ' + (mh === null ? '—' : fmt(mh, 0)));
    meter('g-m-day', td, md, (td === null ? '—' : fmt(td, 0)) + ' / ' + (md === null ? '—' : fmt(md, 0)));
    var dl = toNum(g.daily_loss), dll = toNum(g.daily_loss_limit);
    meter('g-m-loss', dl, dll, (dl === null ? '—' : fmt(dl, dl >= 100 ? 0 : 2)) + ' / ' + (dll === null || dll <= 0 ? 'aus' : fmt(dll, dll % 1 && dll < 100 ? 2 : 0) + cur), 'loss');
    /* Verlustserie */
    var ls = toNum(g.loss_streak), lp = toNum(g.loss_streak_pause);
    var stEl = $('g-streak');
    setHTML(stEl, ls === null ? '—' : '<span class="' + (ls > 0 ? 'down' : '') + '">' + esc(fmt(ls, 0)) + '</span>' +
      (lp !== null && lp > 0 ? '<span class="dim"> / ' + esc(fmt(lp, 0)) + '</span>' : ''));
    $('g-streak-tile').title = 'Verluste in Folge' + (lp !== null && lp > 0 ? ' – ab ' + fmt(lp, 0) + ' macht der Bot eine Pause' : '') +
      (isNum(g.day_stop_streak) ? ', ab ' + fmt(g.day_stop_streak, 0) + ' ist für heute Schluss.' : '.');
    /* Trend */
    var t = obj(g.trend);
    setHTML('g-trend', trendHTML('M5', t.m5) + trendHTML('M15', t.m15) + (g.trend_filter === false ? ' <span class="faint">aus</span>' : ''));
    /* Sperre / Pause */
    var bu = parseTime(g.blocked_until), br = str(g.block_reason);
    if (bu && bu.getTime() < Date.now() - 2000 && !g.day_stopped) { bu = null; br = ''; }   /* abgelaufene Sperre nicht mehr anzeigen */
    var blk = $('g-block');
    if (g.day_stopped || bu || br) {
      var head;
      if (g.day_stopped) head = '<b>Schluss für heute</b>';
      else if (bu) {
        var left = (bu.getTime() - Date.now()) / 1000;
        head = '<b>Pause bis ' + esc(fmtWhen(bu)) + '</b> · ' + esc(fmtLeft(left));
      } else head = '<b>Handel gesperrt</b>';
      setHTML(blk, head + (br ? '<span class="sub">' + esc(br) + '</span>' : ''));
      show(blk, true);
    } else show(blk, false);
    /* Entscheidung */
    var rows = [];
    var blocked = !!(g.day_stopped || bu || br);
    if (g.pending && !blocked) rows.push('<div class="row" title="' + esc('Prüft gerade: ' + g.pending) + '"><b>Prüft gerade:</b> ' + esc(g.pending) + '</div>');
    else if (g.last_decision && !blocked) rows.push('<div class="row" title="' + esc('Letzte Entscheidung: ' + g.last_decision) + '"><b>Zuletzt:</b> ' + esc(g.last_decision) + '</div>');
    var dec = $('g-decision');
    show(dec, rows.length > 0);
    setHTML(dec, rows.join(''));
  }

  /* ───── Lernen (v5) ─────
     Quelle: snapshot.learning (learner.snapshot(); null = Lernmodul fehlt bzw. noch nie gestartet → zuletzt
     bekannter Stand) und snapshot.ai (AICoach.status() + "last" = letzter Bericht). */
  var LEARN_KINDS = { veto: 1, half: 1, model: 1, sltp: 1, probe: 1, info: 1, bonus: 1 };
  var LEARN = { last: null, all: false };
  var AI = { busy: false, waiting: false, since: 0, sawRunning: false, prevLastAt: null, prevRepAt: null, timer: null, seen: null };
  /* Zeitpunkt des zuletzt gelesenen KI-Berichts (nur dieses Fenster/Browser) → „Letzte Analyse“ als neu markieren */
  try { AI.seen = toNum(localStorage.getItem('gs-ai-seen')); } catch (e) { AI.seen = null; }
  function markAiSeen(at) {
    at = toNum(at);
    if (at === null || (AI.seen !== null && at <= AI.seen)) return;
    AI.seen = at;
    try { localStorage.setItem('gs-ai-seen', String(at)); } catch (e) { /* egal */ }
  }

  function learning() {
    var l = objOrNull(snap().learning);
    if (l) LEARN.last = l;
    return l || LEARN.last;
  }
  function aiInfo() { return objOrNull(snap().ai); }
  /* „heute 14:30“ / „gestern 09:12“ / „Mo 12.10. 14:30“ */
  function fmtStamp(d) {
    if (!d) return '';
    var t = pad2(d.getHours()) + ':' + pad2(d.getMinutes()), now = new Date();
    if (d.toDateString() === now.toDateString()) return 'heute ' + t;
    if (d.toDateString() === new Date(now.getTime() - 86400000).toDateString()) return 'gestern ' + t;
    return WD[d.getDay()] + ' ' + pad2(d.getDate()) + '.' + pad2(d.getMonth() + 1) + '. ' + t;
  }
  function facPct(f) { var v = Math.round((f - 1) * 100); return (v >= 0 ? '+' : '−') + Math.abs(v) + ' %'; }
  /* wie learner.variant_text: „Stop und Ziel +25 %“, „Stop +25 %, Ziel +50 %“, „Ziel doppelt so weit“ */
  function variantText(sf, tf) {
    if (Math.abs(sf - 1) < 1e-6 && Math.abs(tf - 1) < 1e-6) return 'Standard-Stop und -Ziel';
    if (Math.abs(sf - tf) < 1e-6) return 'Stop und Ziel ' + facPct(sf);
    var p = [];
    if (Math.abs(sf - 1) > 1e-6) p.push('Stop ' + facPct(sf));
    if (Math.abs(tf - 1) > 1e-6) p.push(Math.abs(tf - 2) < 1e-6 ? 'Ziel doppelt so weit' : 'Ziel ' + facPct(tf));
    return p.join(', ');
  }
  /* Notizen am Trade („Stop und Ziel +25 % (gelernt)“) ohne doppeltes „gelernt“ */
  function learnedNotes(v) {
    return arr(v).map(function (x) { return str(x).replace(/\s*\(gelernt\)\s*$/i, '').trim(); }).filter(Boolean).slice(0, 4);
  }
  /* Gelerntes je Methode (Tooltip der Methoden-Liste) */
  function learnedFor(model) {
    var l = learning();
    if (!l) return '';
    var pm = obj(l.per_model), k = mKey(model), e = null;
    Object.keys(pm).forEach(function (name) { if (!e && mKey(name) === k) e = objOrNull(pm[name]); });
    if (!e) return '';
    var parts = [];
    arr(e.vetoes).forEach(function (t) { if (str(t)) parts.push(str(t) + ' gesperrt'); });
    arr(e.half).forEach(function (t) { if (str(t)) parts.push('halber Einsatz ' + str(t)); });
    if (str(e.model_note)) parts.push(str(e.model_note) + ' – halber Einsatz');
    var sf = toNum(e.sl_factor), tf = toNum(e.tp_factor);
    if (sf !== null && tf !== null && (Math.abs(sf - 1) > 1e-6 || Math.abs(tf - 1) > 1e-6)) parts.push(variantText(sf, tf));
    var pr = objOrNull(e.probe);
    if (pr && str(pr.text)) parts.push(str(pr.text) + (isNum(pr.k) && isNum(pr.need) ? ' (' + pr.k + '/' + pr.need + ')' : ''));
    arr(e.bonus).forEach(function (t) { if (str(t)) parts.push('läuft besser ' + str(t) + ' (nur Info)'); });
    var lines = [];
    if (parts.length) lines.push('Gelernt: ' + parts.join(', ') + (l.enabled === false ? ' (Lernen ist aus – wird nicht angewendet)' : ''));
    var n = toNum(e.n), ex = toNum(e.exp_r);
    if (n) lines.push('Erfahrungen: ' + fmt(n, 0) + (ex !== null ? ' · Ø ' + fmtSigned(ex, 2) + ' R (wie live verwaltet)' : ''));
    return lines.join('\n');
  }
  function adjKind(a) { var k = str(a.kind).toLowerCase(); return LEARN_KINDS[k] ? k : 'other'; }
  function adjTip(a, k) {
    var lines = [(a.model ? a.model + ': ' : '') + str(a.text)];
    var what = {
      veto: 'Gesperrt: Der Bot lässt solche Signale aus.',
      half: 'Halber Einsatz in dieser Lage.',
      model: 'Halber Einsatz für die ganze Methode – sie wird nie ganz gesperrt.',
      sltp: 'Stop weiter, Lot kleiner – Risiko in € gleich.',
      probe: 'Wird gerade ohne Geld erprobt – gilt noch nicht.',
      info: 'Nur zur Info – ändert nichts am Handel.',
      bonus: 'Nur zur Info – ändert nichts am Handel.'
    }[k];
    if (what) lines.push(what);
    var mr = toNum(a.mean_r), txt = str(a.text);
    if (mr !== null && /Ø/.test(txt)) {
      var pc = fmt(Math.abs(mr) * 100, 0) + ' % des Einsatzes';
      lines.push(k === 'sltp' ? 'Ø ' + fmtSigned(mr, 2) + ' R heißt: im Schnitt ' + pc + ' je Trade ' + (mr >= 0 ? 'besser' : 'schlechter') + ' als mit Standard-Stop und -Ziel.'
        : 'Ø ' + fmtSigned(mr, 2) + ' R heißt: ' + (mr < 0 ? 'verliert' : 'gewinnt') + ' im Schnitt ' + pc + ' je Trade.');
    }
    var ir = toNum(a.impact_r), nb = toNum(a.n_blocked);
    if (nb !== null && nb > 0 && ir !== null) {
      var sig = fmt(nb, 0) + ' Signal' + (nb === 1 ? '' : 'e');
      if (k === 'veto') lines.push('Seit der Sperre ' + sig + ' ausgelassen – ' + (ir < 0 ? 'hätten zusammen ' + fmtSigned(ir, 1) + ' R gekostet.'
        : ir > 0 ? 'dadurch ' + fmtSigned(ir, 1) + ' R verpasst.' : 'unterm Strich ±0 R.'));
      else if (k === 'half' || k === 'model') lines.push('Seither ' + sig + ' mit halbem Einsatz – mit vollem Einsatz wären es zusammen ' + fmtSigned(ir, 1) + ' R gewesen.');
    }
    var conf = str(a.confidence).toLowerCase();
    if (conf === 'vorläufig') lines.push('Vorläufig: noch wenige Daten – kann sich wieder ändern.');
    else if (conf === 'deutlich') lines.push('Deutlich: über viele Signale bestätigt.');
    var since = parseTime(a.since);
    if (since) lines.push('Gilt seit ' + fmtStamp(since) + '.');
    return lines.join('\n');
  }
  function adjRowHTML(a) {
    a = obj(a);
    var k = adjKind(a), txt = str(a.text).trim();
    if (!txt) return '';
    if (k === 'probe' && !/testet/i.test(txt)) txt += ' (testet)';
    if ((k === 'info' || k === 'bonus') && !/nur info/i.test(txt)) txt += ' (nur Info)';
    var tail = str(a.confidence).toLowerCase() === 'vorläufig' && k !== 'probe' ? ' · vorläufig' : '';
    return '<li class="l-row k-' + k + '" title="' + esc(adjTip(a, k)) + '"><i class="l-dot"></i><span class="l-txt">' +
      (a.model ? '<b>' + esc(a.model) + '</b> ' : '') + '<span class="l-what">' + esc(txt) + '</span>' +
      (tail ? '<span class="l-sfx">' + esc(tail) + '</span>' : '') + '</span></li>';
  }

  function renderLearn() {
    var raw = objOrNull(snap().learning), l = learning(), ai = aiInfo();
    aiWatch(ai);
    /* Kopf: Anzahl Erfahrungen */
    var n = l ? toNum(l.experiences) : null, open = l ? toNum(l.open) : null;
    var stale = !!l && (!raw || l.running === false);
    var meta = $('l-meta');
    setText(meta, l && n !== null ? fmt(n, 0) + ' Erfahrung' + (n === 1 ? '' : 'en') + (l.sim ? ' (Simulation)' : '') : '—');
    toggle(meta, 'stale', stale);
    meta.title = l && n !== null ? fmt(n, 0) + ' abgeschlossene Erfahrungen – Signale, die der Bot ohne Geld bis zum Ende verfolgt hat' +
      (open ? ' (' + fmt(open, 0) + ' laufen noch)' : '') + '.' + (l.sim ? '\nGilt für den Simulator – das echte Konto lernt getrennt.' : '') +
      (stale ? '\nStand vom letzten Lauf (Bot gestoppt).' : '') : '';
    /* Statuszeile: Treffer-Modell bzw. Fehler / aus */
    var stEl = $('l-status'), stTxt, stCls = 'l-status', stTip = '';
    if (!l) stTxt = S.connected ? 'Startet mit dem Bot.' : 'Keine Verbindung zum Bot.';
    else if (str(l.learning_error)) { stTxt = str(l.learning_error); stCls += ' err'; }
    else if (l.enabled === false) stTxt = 'Lernen ist aus – der Bot sammelt weiter Erfahrung, wendet aber nichts an (Einstellungen → Lernen).';
    else {
      var pm = obj(l.p_model);
      stTxt = str(pm.text) || 'Treffer-Modell: lernt noch';
      if (pm.active === true) stCls += ' on';
      stTip = 'Das Treffer-Modell schätzt aus vielen Merkmalen, wie wahrscheinlich ein Signal gewinnt. Es wird erst aktiv, wenn es ' +
        'nachweislich besser schätzt als der einfache Durchschnitt – und macht den Bot dann nur wählerischer, nie mutiger.';
    }
    setText(stEl, stTxt);
    setCls(stEl, stCls);
    stEl.title = stTip ? stTxt + '\n' + stTip : stTxt;
    /* Gelernte Anpassungen (wichtigste zuerst, 4 sichtbar) */
    var adj = l ? arr(l.adjustments).filter(function (a) { return a && str(a.text).trim(); }).slice(0, 8) : [];
    var list = $('l-list'), html = '';
    if (l) {
      if (!adj.length) {
        html = '<li class="l-empty">' + (n ? 'Bisher nichts eindeutig – der Bot handelt wie eingestellt und sammelt weiter.'
          : 'Sammelt Erfahrungen – nach den ersten Signalen steht hier, was der Bot gelernt hat.') + '</li>';
      } else {
        if (adj.length <= 4) LEARN.all = false;
        html = (LEARN.all ? adj : adj.slice(0, 4)).map(adjRowHTML).join('');
        if (adj.length > 4) html += '<li class="l-more"><button type="button" class="link-btn" data-l-more="1">' +
          (LEARN.all ? 'Weniger anzeigen' : '+ ' + (adj.length - 4) + ' weitere') + '</button></li>';
      }
    }
    setHTML(list, html);
    show(list, !!l);
    setCls(list, 'l-list' + (l && l.enabled === false ? ' off' : ''));
    /* KI-Analyse */
    var aiOn = !!(ai && ai.enabled), busy = AI.busy || !!(ai && ai.running);
    var btn = $('l-ai');
    show(btn, aiOn || AI.busy);
    btn.disabled = busy || !S.connected;
    toggle(btn, 'busy', busy);
    var secs = AI.busy ? Math.floor((Date.now() - AI.since) / 1000) : 0;
    setText('l-ai-lbl', busy ? 'Analysiere …' + (secs >= 1 ? ' ' + secs + ' s' : '') : 'KI-Analyse');
    var wait = ai ? toNum(ai.next_manual_in) : null;
    btn.title = busy ? 'Die KI wertet gerade Trades und Gelerntes aus – das dauert meist unter einer Minute.'
      : 'Claude (KI) wertet deine Trades und das Gelernte aus und schreibt dir auf Deutsch, was gut und schlecht lief – nur Vorschläge, ändert nichts am Bot.' +
        (wait !== null && wait > 0 ? '\nNächste Analyse in ' + minutesText(Math.ceil(wait / 60)) + ' möglich.' : '') +
        (ai && ai.cost_hint ? '\n' + ai.cost_hint : '');
    var rep = ai ? objOrNull(ai.last) : null, hasRep = !!(rep && str(rep.text).trim());
    var lastBtn = $('l-ai-last');
    show(lastBtn, hasRep && !busy);   /* während der Analyse Platz für „Analysiere … 12 s“ */
    var repAt = hasRep ? toNum(rep.at) : null, isNew = repAt !== null && (AI.seen === null || repAt > AI.seen);
    toggle(lastBtn, 'new', isNew);
    lastBtn.title = hasRep ? (isNew ? 'Neue KI-Analyse lesen (' : 'Letzte KI-Analyse lesen (') + (fmtStamp(parseTime(rep.at)) || 'ohne Datum') + ')' : '';
    var errTxt = aiOn && !busy && ai && str(ai.error) ? 'KI-Analyse' + (parseTime(ai.last_at) ? ' (' + fmtStamp(parseTime(ai.last_at)) + ')' : '') +
      ': ' + str(ai.error) : '';
    var errEl = $('l-ai-err');
    setText(errEl, errTxt);
    errEl.title = errTxt;
    show(errEl, !!errTxt);
    /* Zurücksetzen – nur, wenn es etwas zu vergessen gibt */
    var rs = $('l-reset');
    var canReset = !!l && ((n !== null && n > 0) || adj.length > 0 || !!str(l.learning_error));
    show(rs, canReset);
    rs.disabled = !S.connected || !!S.busy.learnReset;
    show('l-foot', !btn.hidden || !lastBtn.hidden || canReset);
  }

  /* KI-Analyse starten. Alter Server: Antwort enthält den Bericht. Neuer Server: Antwort {ok, state: "läuft"} sofort,
     Ergebnis kommt über snapshot.ai (aiWatch). */
  async function runAi() {
    var ai = aiInfo();
    if (AI.busy || (ai && ai.running)) return;
    AI.busy = true;
    AI.waiting = false;
    AI.sawRunning = false;
    AI.since = Date.now();
    AI.prevLastAt = ai ? toNum(ai.last_at) : null;
    AI.prevRepAt = ai && ai.last ? toNum(ai.last.at) : null;
    renderLearn();
    var r;
    try {
      r = await post('/api/ai/analyze', {});
    } catch (e) {
      aiDone();
      toast('KI-Analyse', e.message, 'down', 9000);
      Sound.play('error');
      return;
    }
    var rep = r ? objOrNull(r.report) : null;
    if (rep && str(rep.text).trim()) { aiDone(); openAiReport(rep); return; }
    AI.waiting = true;
    clearTimeout(AI.timer);
    AI.timer = setTimeout(function () {
      if (!AI.waiting) return;
      aiDone();
      toast('KI-Analyse', 'Nach 6 Minuten noch keine Antwort – bitte später erneut versuchen.', 'warn', 9000);
    }, 360000);
    renderLearn();
  }
  function aiDone() {
    AI.busy = false;
    AI.waiting = false;
    clearTimeout(AI.timer);
    renderLearn();
  }
  function aiWatch(ai) {
    if (!AI.waiting || !ai) return;
    if (ai.running) { AI.sawRunning = true; return; }
    var lastAt = toNum(ai.last_at), rep = objOrNull(ai.last), repAt = rep ? toNum(rep.at) : null;
    var changed = lastAt !== null && lastAt !== AI.prevLastAt;
    if (!changed && !AI.sawRunning && Date.now() - AI.since < 8000) return;   /* noch nicht angelaufen */
    AI.busy = false;
    AI.waiting = false;
    clearTimeout(AI.timer);
    var newRep = !!(rep && str(rep.text).trim() && repAt !== null && repAt !== AI.prevRepAt);
    if (newRep && !(str(ai.error) && changed && lastAt !== repAt)) setTimeout(function () { openAiReport(rep); }, 0);
    else if (str(ai.error)) { toast('KI-Analyse', str(ai.error), 'down', 9000); Sound.play('error'); }
    else toast('KI-Analyse', 'Kein neues Ergebnis' + (ai.state ? ' (Status: ' + ai.state + ')' : '') + '.', 'warn', 7000);
  }
  function openAiReport(rep) {
    var ai = aiInfo() || {};
    rep = objOrNull(rep) || objOrNull(ai.last);
    if (!rep || !str(rep.text).trim()) { toast('KI-Analyse', 'Noch keine Analyse vorhanden.', 'warn', 4500); return; }
    var old = findModal('ai');
    if (old) old.close();
    markAiSeen(rep.at);
    renderLearn();
    var meta = [fmtStamp(parseTime(rep.at)), rep.reason === 'daily' ? 'Tagesanalyse' : 'auf Knopfdruck', str(rep.model)].filter(Boolean).join(' · ');
    var m = openModal({
      name: 'ai', cls: 'ai-modal', title: 'KI-Analyse',
      body: '<div class="ai-meta">' + esc(meta) + '</div><div class="ai-text">' + esc(str(rep.text).trim()) + '</div>' +
        '<div class="callout">Nur Vorschläge – die KI ändert nichts am Bot. Vergangene Ergebnisse sind keine Garantie für die Zukunft.</div>' +
        (ai.cost_hint ? '<div class="ai-cost">' + esc(ai.cost_hint) + '</div>' : ''),
      actions: [{ label: 'Schließen', cls: 'primary', focus: true }]
    });
    /* Im Snapshot ist der Text auf 4000 Zeichen gekürzt → Volltext nachladen */
    if (str(rep.text).length >= 3990) {
      fetch('/api/ai/report', { headers: { 'X-Token': TOKEN }, cache: 'no-store' }).then(function (r) { return r.ok ? r.json() : null; })
        .then(function (j) {
          var full = j && objOrNull(j.report);
          var box = m.closed ? null : m.body.querySelector('.ai-text');
          if (box && full && str(full.text).length > str(rep.text).length) box.textContent = str(full.text).trim();
        }).catch(function () { /* gekürzter Text bleibt */ });
    }
  }
  async function resetLearning() {
    var l = learning();
    if (!l || S.busy.learnReset) return;
    var n = toNum(l.experiences) || 0, na = arr(l.adjustments).length;
    var ok = await confirmBox({
      title: 'Gelerntes zurücksetzen', icon: 'reset', kind: 'danger', okCls: 'danger', focusCancel: true,
      html: '<p><b>Alles Gelernte vergessen?</b></p><p class="dim">Der Bot verwirft ' +
        (n ? fmt(n, 0) + ' Erfahrung' + (n === 1 ? '' : 'en') : 'alle Erfahrungen') +
        (na ? ' und ' + na + ' gelernte Anpassung' + (na === 1 ? '' : 'en') + ' (Sperren, halber Einsatz, Stop/Ziel)' : '') +
        (l.sim ? ' des Simulators' : ' dieses Kontos') + ' und lernt danach von vorn. Trades und Journal bleiben erhalten.</p>',
      okLabel: 'Ja, zurücksetzen'
    });
    if (!ok) return;
    S.busy.learnReset = true;
    renderLearn();
    try {
      var r = await run('learnReset', '/api/learning/reset', {}, 'Lernen');
      if (r) { LEARN.last = null; LEARN.all = false; }
    } finally {
      S.busy.learnReset = false;
      renderLearn();
    }
  }
  $('l-ai').addEventListener('click', function () { runAi(); });
  $('l-ai-last').addEventListener('click', function () { openAiReport(null); });
  $('l-reset').addEventListener('click', function () { resetLearning(); });
  $('l-list').addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('[data-l-more]') : null;
    if (!b) return;
    LEARN.all = !LEARN.all;
    renderLearn();
  });

  function renderPositions() {
    var s = snap(), d = digits(), ps = arr(s.positions).filter(Boolean), cur = curSfx();
    var html;
    if (!ps.length) {
      html = '<tr class="empty"><td colspan="9">Keine offenen Positionen</td></tr>';
    } else {
      html = ps.map(function (p) {
        var side = String(p.side || '').toUpperCase();
        var buy = side === 'BUY';
        var pr = toNum(p.profit);
        function px(v) { v = toNum(v); return v === null || v === 0 ? '—' : fmt(v, d); }
        return '<tr title="Ticket #' + esc(p.ticket != null ? p.ticket : '—') + '">' +
          '<td><span class="side ' + (buy ? 'buy' : 'sell') + '">' + (buy ? '▲ KAUF' : side === 'SELL' ? '▼ VERKAUF' : esc(side || '—')) + '</span></td>' +
          '<td class="r num c-opt3">' + esc(fmt(p.volume, 2)) + '</td>' +
          '<td class="r num">' + esc(px(p.price_open)) + '</td>' +
          '<td class="r num c-opt2">' + esc(px(p.price_current)) + '</td>' +
          '<td class="r num down">' + esc(px(p.sl)) + '</td>' +
          '<td class="r num up">' + esc(px(p.tp)) + '</td>' +
          '<td class="r num ' + (pr > 0 ? 'up' : pr < 0 ? 'down' : '') + '">' + esc(fmtSigned(pr, 2)) + '</td>' +
          '<td class="c-opt">' + esc(p.model || '—') + (p.bot === false ? '<span class="ext">extern</span>' : '') + '</td>' +
          '<td class="r num c-opt2 dim">' + esc(fmtDur(p.age_sec)) + '</td></tr>';
      }).join('');
    }
    setHTML('pos-body', html);
    var tot = ps.reduce(function (a, p) { var v = toNum(p.profit); return a + (v || 0); }, 0);
    var tEl = $('pos-title-r');
    setText(tEl, ps.length ? ps.length + ' offen · ' + fmtSigned(tot, 2) + cur : '');
    signCls(tEl, ps.length ? tot : null);
  }

  function renderJournal() {
    var s = snap(), cl = arr(s.closed).filter(Boolean), st = objOrNull(s.stats), cur = curSfx();
    /* Kennzahlen im Kopf */
    var trades = st ? toNum(st.trades) : null, wins = st ? toNum(st.wins) : null, losses = st ? toNum(st.losses) : null;
    if (trades === null && cl.length) trades = cl.length;
    var wr = null;
    if (trades && wins !== null) wr = wins / trades * 100;
    var pf = st ? toNum(st.profit_factor) : null, net = st ? toNum(st.net) : null;
    var line = '';
    if (trades !== null) {
      line = '<span><b>' + esc(fmt(trades, 0)) + '</b> Trades</span>' +
        (wr !== null ? '<span><b>' + esc(fmt(wr, 0)) + ' %</b> Treffer</span>' : '') +
        '<span class="st-opt">PF <b>' + esc(pf !== null ? fmt(pf, 2) : (wins && !losses ? '∞' : '—')) + '</b></span>' +
        (net !== null ? '<span>Netto <b class="' + (net > 0 ? 'up' : net < 0 ? 'down' : '') + '">' + esc(fmtSigned(net, 2) + cur) + '</b></span>' : '');
    }
    setHTML('st-line', line);

    var key = cl.length + '|' + cl.slice(0, 60).map(function (c) { return c.ticket + ':' + c.profit + ':' + c.closed; }).join(',');
    var body = $('j-body');
    if (body._key === key) return;
    body._key = key;
    var d = digits();
    var seen = S.seenClosed;
    var nowSeen = {};
    var html;
    if (!cl.length) {
      html = '<tr class="empty"><td colspan="6">Noch keine abgeschlossenen Trades</td></tr>';
    } else {
      html = cl.slice(0, 60).map(function (c) {
        var side = String(c.side || '').toUpperCase(), buy = side === 'BUY';
        var pr = toNum(c.profit);
        var id = String(c.ticket) + '|' + c.closed;
        nowSeen[id] = 1;
        var isNew = seen && !seen[id];
        var tip = '#' + (c.ticket != null ? c.ticket : '—') + ' · ' + fmt(c.volume, 2) + ' Lot · ' + fmt(c.entry, d) + ' → ' + fmt(c.exit, d) +
          '\nGeöffnet ' + fmtClock(c.opened, true) + ' · Geschlossen ' + fmtClock(c.closed, true) + ' · Dauer ' + fmtDur(c.duration_sec);
        return '<tr' + (isNew ? ' class="new"' : '') + ' title="' + esc(tip) + '">' +
          '<td class="num dim">' + esc(fmtClock(c.closed, false)) + '</td>' +
          '<td><span class="side ' + (buy ? 'buy' : 'sell') + '">' + (buy ? '▲ KAUF' : side === 'SELL' ? '▼ VERKAUF' : esc(side || '—')) + '</span></td>' +
          '<td>' + esc(c.model || '—') + '</td>' +
          '<td class="reason">' + esc(c.reason || '—') + '</td>' +
          '<td class="r num c-opt dim">' + esc(fmtDur(c.duration_sec)) + '</td>' +
          '<td class="r num ' + (pr > 0 ? 'up' : pr < 0 ? 'down' : '') + '">' + esc(fmtSigned(pr, 2)) + '</td></tr>';
      }).join('');
    }
    S.seenClosed = nowSeen;
    setHTML(body, html);
  }

  /* ───── News ───── */
  function newsLevel(n) {
    if (!n) return null;
    if (n.enabled === false) return 'OFF';
    var l = str(n.level).toUpperCase();
    return LEVELS[l] ? l : null;
  }
  function renderNewsPill(n) {
    var lv = newsLevel(n), pill = $('h-news');
    var txt, cls;
    if (!S.connected || !n) { txt = '—'; cls = 'lv-none'; }
    else if (lv === 'OFF') { txt = 'aus'; cls = 'lv-none'; }
    else if (lv) { txt = LEVELS[lv][0]; cls = LEVELS[lv][1]; }
    else { txt = '—'; cls = 'lv-none'; }
    setText('h-news-txt', txt);
    setCls(pill, 'pill news-pill ' + cls);
    pill.title = n && n.reason ? 'News: ' + n.reason : 'Nachrichtenlage';
  }
  function eventRow(ev, nowMs) {
    ev = obj(ev);
    var d = parseTime(ev.time);
    var sec = d ? (d.getTime() - nowMs) / 1000 : (isNum(ev.minutes) ? ev.minutes * 60 : null);
    var high = str(ev.impact).toLowerCase() === 'high';
    var title = ev.title_de || ev.title || 'Termin';
    var cls = (high ? 'high' : 'medium') + (ev.active ? ' active' : '') + (sec !== null && sec < 0 ? ' past' : '');
    var tip = title + (ev.title_de && ev.title && ev.title_de !== ev.title ? ' (' + ev.title + ')' : '') +
      (ev.country ? ' · ' + ev.country : '') + (high ? ' · hohe Wirkung' : ' · mittlere Wirkung') +
      (ev.forecast ? '\nPrognose: ' + ev.forecast : '') + (ev.previous ? (ev.forecast ? ' · ' : '\n') + 'Vorher: ' + ev.previous : '');
    var inTxt = sec === null ? '' : (sec < 0 && ev.active ? 'seit ' + minutesText(Math.max(1, Math.floor(-sec / 60))) : fmtIn(sec));
    return '<li class="' + cls + '" title="' + esc(tip) + '"><span class="t">' + esc(d ? fmtWhen(d) : '—') + '</span><i class="imp"></i>' +
      '<span class="ttl">' + esc(title) + '</span><span class="in">' + esc(inTxt) + '</span></li>';
  }
  function headlineKey(list) {
    return list.map(function (h) { h = obj(h); return (h.id || h.time + h.title) + ':' + h.impact + ':' + h.bias + ':' + h.stop_min; }).join('|');
  }
  function headlineHTML(h, nowMs) {
    h = obj(h);
    var d = parseTime(h.time);
    var trump = /trump/i.test(str(h.source));
    var imp = str(h.impact).toLowerCase();
    var b = toNum(h.bias);
    var fresh = d && nowMs - d.getTime() < 10 * 60000;
    var tags = arr(h.tags).slice(0, 2).map(String).join(' · ');
    var link = safeLink(h.link);
    var biasHTML = b > 0 ? '<span class="bias up" title="eher positiv für Gold">▲ Gold</span>'
      : b < 0 ? '<span class="bias down" title="eher negativ für Gold">▼ Gold</span>' : '';
    var stopMin = toNum(h.stop_min), sev = toNum(h.severity);
    var stopHTML = stopMin !== null && stopMin > 0
      ? '<span class="hl-stop' + (stopMin >= 10 ? ' big' : '') + '" title="' + esc('Schwere ' + fmt(sev || 0, 1) + '/10' +
        (h.severity_text ? ' – ' + h.severity_text : '') + '\nDer Bot pausiert nach dieser Meldung ' + stopMin + ' Min.') + '">' +
        'Pause ' + esc(fmt(stopMin, 0)) + ' Min</span>' : '';
    var inner = '<div class="hl-meta"><span class="src' + (trump ? ' trump' : '') + '">' + (trump ? 'Trump' : 'FJ') + '</span>' +
      '<span class="t">' + esc(d ? fmtWhen(d) : '—') + '</span>' +
      '<i class="imp ' + esc(imp) + '" title="' + (imp === 'high' ? 'hohe Wirkung' : imp === 'medium' ? 'mittlere Wirkung' : 'geringe Wirkung') + '"></i>' +
      (tags ? '<span class="tg">' + esc(tags) + '</span>' : '') + stopHTML + biasHTML + '</div>' +
      '<div class="hl-title">' + esc(h.title || '') + '</div>';
    var cls = 'hl ' + (imp === 'high' ? 'high' : imp === 'medium' ? 'medium' : 'low') + (fresh ? ' fresh' : '');
    var tip = (h.title || '') + (link ? '\n\nKlicken öffnet die Meldung im Browser.' : '');
    return '<li>' + (link ? '<a class="' + cls + '" href="' + esc(link) + '" target="_blank" rel="noopener noreferrer" title="' + esc(tip) + '">' + inner + '</a>'
      : '<div class="' + cls + '" title="' + esc(tip) + '">' + inner + '</div>') + '</li>';
  }
  function renderNews() {
    var s = snap(), n = objOrNull(s.news), nowMs = Date.now();
    renderNewsPill(n);
    var lv = newsLevel(n);
    var box = $('n-level');
    var name, cls, reason, until = '';
    if (!S.connected) { name = '—'; cls = 'lv-none'; reason = 'Keine Verbindung zum Bot.'; }
    else if (!n) {
      name = 'Keine Daten'; cls = 'lv-none';
      reason = s.status === 'STOPPED' || !s.status ? 'Die Nachrichtenlage wird geprüft, sobald der Bot läuft.' : 'Noch keine Nachrichtendaten.';
    } else if (lv === 'OFF') { name = 'Aus'; cls = 'lv-off'; reason = 'Die News-Prüfung ist ausgeschaltet (Einstellungen → News).'; }
    else {
      var L = LEVELS[lv] || ['—', 'lv-none'];
      name = L[0]; cls = L[1];
      reason = n.reason || (lv === 'NORMAL' ? 'Keine wichtigen Nachrichten – normaler Handel.' : '');
      var ud = lv !== 'NORMAL' ? parseTime(n.until) : null;
      if (ud && ud.getTime() > nowMs) until = 'bis ' + fmtWhen(ud) + ' · ' + fmtLeft((ud.getTime() - nowMs) / 1000);
    }
    setCls(box, 'n-level ' + cls);
    toggle('p-news', 'is-off', !n || lv === 'OFF');
    setText('n-lv-name', name);
    setText('n-lv-until', until);
    setText('n-lv-reason', reason);
    $('n-lv-reason').title = reason;
    var more = n && lv && lv !== 'OFF' ? arr(n.reasons).map(String).filter(function (r) { return r && r !== n.reason; }).slice(0, 1) : [];
    show('n-lv-more', more.length > 0);
    setHTML('n-lv-more', more.map(function (r) { return '<li title="' + esc(r) + '">' + esc(r) + '</li>'; }).join(''));

    /* Gold-Tendenz */
    var b = n && lv !== 'OFF' ? toNum(n.bias) : null;
    var fill = $('n-bias-fill'), bt = $('n-bias-txt');
    if (b === null) {
      fill.style.left = '50%'; fill.style.width = '0';
      setText(bt, '—');
      setCls(bt, '');
      setCls(fill, 'bias-fill');
    } else {
      b = clamp(b, -1, 1);
      var w = Math.abs(b) * 50;
      fill.style.left = (b >= 0 ? 50 : 50 - w) + '%';
      fill.style.width = w + '%';
      setCls(fill, 'bias-fill' + (b > 0.001 ? ' up' : b < -0.001 ? ' down' : ''));
      var btxt = n.bias_text || (Math.abs(b) < 0.15 ? 'neutral für Gold' : (Math.abs(b) >= 0.5 ? 'deutlich ' : 'leicht ') + (b > 0 ? 'positiv' : 'negativ') + ' für Gold');
      btxt = btxt.replace(/\s*für Gold\s*$/i, '');
      setText(bt, btxt.charAt(0).toUpperCase() + btxt.slice(1) + ' (' + fmtSigned(b, 2) + ')');
      bt.title = n.bias_text || '';
      setCls(bt, Math.abs(b) >= 0.15 ? (b > 0 ? 'up' : 'down') : '');
    }

    /* Termine */
    var srcs = n ? obj(n.sources) : {};
    var evs = n && lv !== 'OFF' ? arr(n.upcoming).filter(Boolean) : [];
    var evHTML;
    if (!n || lv === 'OFF') evHTML = '<li class="n-empty">—</li>';
    else if (!evs.length) {
      var cal = obj(srcs.calendar);
      evHTML = '<li class="n-empty">' + (cal.enabled === false ? 'Wirtschaftskalender ausgeschaltet.' : 'Keine wichtigen US-Termine in den nächsten 36 Std.') + '</li>';
    } else {
      var nShow = S.evAll ? 8 : 2;
      evHTML = evs.slice(0, nShow).map(function (ev) { return eventRow(ev, nowMs); }).join('') +
        (evs.length > 2 ? '<li class="more"><button type="button" class="link-btn" data-ev-more="1">' +
          (S.evAll ? 'Weniger anzeigen' : '+ ' + (Math.min(evs.length, 8) - 2) + ' weitere Termine') + '</button></li>' : '');
    }
    setHTML('n-events', evHTML);

    /* Schlagzeilen (nur neu aufbauen, wenn sich die Liste ändert; Uhrzeiten sind absolut) */
    var hl = n && lv !== 'OFF' ? arr(n.headlines).filter(Boolean).slice(0, 40) : [];
    var list = $('n-heads');
    var minuteKey = Math.floor(nowMs / 60000);
    var hk = (n ? 'n' : 'x') + (lv || '') + '|' + headlineKey(hl) + '|' + minuteKey;
    if (list._key !== hk) {
      list._key = hk;
      var st = list.scrollTop;
      if (!n || lv === 'OFF') list.innerHTML = '<li class="n-empty">—</li>';
      else if (!hl.length) list.innerHTML = '<li class="n-empty">Noch keine Schlagzeilen.</li>';
      else list.innerHTML = hl.map(function (h) { return headlineHTML(h, nowMs); }).join('');
      list.scrollTop = st;
    }
    setText('n-hl-count', hl.length ? String(hl.length) : '');

    /* Quellen */
    var srcHTML = '';
    if (n) {
      [['calendar', 'Kalender'], ['headlines', 'FJ'], ['trump', 'Trump']].forEach(function (k) {
        var q = objOrNull(srcs[k[0]]);
        if (!q) return;
        var state = str(q.state) || (q.enabled === false ? 'off' : q.ok ? 'ok' : 'error');
        var c = q.enabled === false || state === 'off' ? 'off' : state === 'ok' || (q.ok && state !== 'error') ? 'ok' : state === 'cached' || state === 'loading' ? 'warn' : 'error';
        var upd = parseTime(q.updated);
        var tip = (q.label || k[1]) + ': ' + (c === 'off' ? 'ausgeschaltet' : c === 'ok' ? 'aktuell' + (upd ? ', Stand ' + fmtClock(q.updated, false) : '') : (q.error || 'nicht erreichbar') + (upd ? ' (letzter Abruf ' + fmtClock(q.updated, false) + ')' : ''));
        srcHTML += '<span class="src-dot ' + c + '" title="' + esc(tip) + '"><i></i>' + esc(k[1]) + '</span>';
      });
    }
    setHTML('n-sources', srcHTML);
    if (n && n.note) setText('n-note', n.note);
  }

  /* ───── Methoden (ersetzt „Signal-Qualität“) ─────
     Quelle: guard.methods (v3) → guard.quality (ältere Server) → bekannte Liste aus den Einstellungen (Bot gestoppt). */
  var METHODS = [
    { model: 'Breakout', key: 'METHOD_BREAKOUT', sc: 'bo', tip: 'Ausbruch: handelt, wenn der Kurs mit Schwung aus seiner Spanne ausbricht.' },
    { model: 'Reversion', key: 'METHOD_REVERSION', sc: 'mr', tip: 'Rücklauf: handelt Übertreibungen zurück zur Mitte – vor allem in ruhigen Phasen.' },
    { model: 'Pullback', key: 'METHOD_PULLBACK', sc: 'pb', tip: 'Trend mit Rücksetzer: steigt nach einem Rücksetzer in Richtung des M5/M15-Trends ein.' },
    { model: 'Range-Ausbruch', key: 'METHOD_RANGE', sc: 'rb', tip: 'Ausbruch aus der Asien-Spanne zur London-Eröffnung (07–10 Uhr London-Zeit).' },
    { model: 'Liquiditäts-Sweep', key: 'METHOD_SWEEP', tip: 'Stop-Jagd-Umkehr: Kurs sticht kurz unter das Tief (über das Hoch) von Vortag, Asien-Spanne oder letzter Stunde und kommt sofort zurück.' },
    { model: 'Squeeze-Ausbruch', key: 'METHOD_SQUEEZE', tip: 'Erster kräftiger Ausbruch nach mindestens 10 sehr ruhigen Minuten.' },
    { model: 'Trend-Dip', key: 'METHOD_TREND_DIP', tip: 'Kurzer, übertriebener Rücksetzer (RSI-2) im gleichgerichteten M5/M15-Trend, Einstieg nach Bestätigungs-Kerze.' },
    { model: 'Sitzungs-Mittel', key: 'METHOD_SESSION_MEAN', tip: 'Rückkehr zum Durchschnittskurs der laufenden Sitzung nach mehr als 2 Standardabweichungen.' },
    { model: 'NY-Eröffnung', key: 'METHOD_NY_OPEN', tip: 'Ausbruch aus der Spanne 09:30–09:45 New York, gehandelt bis 11:30 NY.' },
    { model: 'Marken-Abpraller', key: 'METHOD_LEVEL', tip: 'Ablehnungs-Kerze an runder 5-USD-Marke oder Vortags-Pivot, Einstieg nach Bestätigungs-Kerze.' },
    { model: 'Inside-Bar', key: 'METHOD_INSIDE_BAR', tip: 'Ausbruch aus einer 5-Minuten-Inside-Bar in Trendrichtung.' },
    { model: 'RSI-Divergenz', key: 'METHOD_DIVERGENCE', tip: 'Neues Hoch/Tief mit schwächerem RSI – Umkehr nach Bestätigungs-Kerze.' },
    { model: 'News-Momentum', key: 'METHOD_NEWS_MOMENTUM', news: true, tip: 'Nach wichtigen Daten in Richtung der Überraschung handeln (2–20 Min nach der Veröffentlichung, halbes Risiko).' },
    { model: 'News-Fade', key: 'METHOD_NEWS_FADE', news: true, tip: 'Überreaktionen nach Nachrichten zurückhandeln (halbes Risiko).' }
  ];
  function mKey(name) { return str(name).toLowerCase().replace(/[^a-z0-9äöüß]/g, ''); }
  function methodDef(name) {
    var k = mKey(name);
    for (var i = 0; i < METHODS.length; i++) if (mKey(METHODS[i].model) === k) return METHODS[i];
    return null;
  }
  function isNewsMethod(m, def) { return m.news === true || (def && def.news) || /news|nachricht/i.test(str(m.model)); }
  function methodRows(g) {
    var e = env();
    if (g && arr(g.methods).length) return arr(g.methods).filter(function (m) { return m && m.model; });
    if (g && arr(g.quality).length) {
      return arr(g.quality).filter(function (m) { return m && m.model; }).map(function (q) {
        return { model: q.model, enabled: q.enabled, n: q.n, need: q.need, winrate: q.winrate, expectancy_r: q.expectancy_r,
          live: q.live, status: q.status, why: q.why || q.status };
      });
    }
    if (g) return [];
    /* Bot gestoppt: Liste aus den Einstellungen (nur Methoden, die dieser Server kennt) */
    var known = METHODS.filter(function (d) { return Object.prototype.hasOwnProperty.call(e, d.key); });
    var list = known.length ? known : METHODS.slice(0, 2);
    var newsTrading = Object.prototype.hasOwnProperty.call(e, 'NEWS_TRADING') ? toBool(e.NEWS_TRADING) : true;
    return list.map(function (d) {
      var on = Object.prototype.hasOwnProperty.call(e, d.key) ? toBool(e[d.key]) : true;
      var why = '';
      if (!on) why = 'Aus (Einstellungen → Methoden)';
      else if (d.news && !newsTrading) { on = false; why = 'Aus – „Nach Nachrichten handeln“ ist ausgeschaltet'; }
      return { model: d.model, enabled: on, why: why, stopped: true };
    });
  }
  var STATE_KEYS = { aus: 'off', lernt: 'learn', gesperrt: 'block', wartet: 'wait', live: 'live' };
  function methodState(m) {
    var n = toNum(m.n), need = toNum(m.need);
    var why = str(m.why);
    if (m.enabled === false) return { key: 'off', label: 'Aus' };
    if (m.stopped) return { key: 'none', label: '' };
    var sk = STATE_KEYS[str(m.state).toLowerCase()];
    if (sk) {
      if (sk === 'learn') return { key: 'learn', label: n !== null && need ? 'Lernt ' + fmt(n, 0) + '/' + fmt(need, 0) : 'Lernt' };
      return { key: sk, label: { off: 'Aus', block: 'Gesperrt', wait: 'Wartet', live: 'Live' }[sk] };
    }
    if (need !== null && need > 0 && n !== null && n < need) return { key: 'learn', label: 'Lernt ' + fmt(n, 0) + '/' + fmt(need, 0) };
    if (m.live === false) return { key: 'block', label: 'Gesperrt' };
    if (m.active === false) {
      return /gesperrt|sperre|stopp|blockiert|verboten|nicht erlaubt/i.test(why) ? { key: 'block', label: 'Gesperrt' } : { key: 'wait', label: 'Wartet' };
    }
    return { key: 'live', label: 'Live' };
  }
  function methodHTML(m, hot) {
    var def = methodDef(m.model), news = isNewsMethod(m, def);
    var st = methodState(m);
    var n = toNum(m.n), need = toNum(m.need), wr = toNum(m.winrate), ex = toNum(m.expectancy_r);
    if (wr !== null && wr <= 1) wr *= 100;
    var why = str(m.why).trim();
    if (!why && st.key === 'learn') why = 'Sammelt Schatten-Trades ohne Geld (' + fmt(n, 0) + ' von ' + fmt(need, 0) + ').';
    if (!why && st.key === 'block' && m.live === false) why = 'Im Schattenhandel noch zu schwach.';
    /* rechts: kurze Kennzahl – Lernstand, sonst Trefferquote */
    var stat = st.key === 'learn' && n !== null && need ? fmt(n, 0) + '/' + fmt(need, 0)
      : wr !== null ? fmt(wr, 0) + ' %' : st.key === 'off' ? 'aus' : '';
    var lbl = str(m.label).trim();
    var tip = str(m.model) + (lbl && lbl !== str(m.model) ? ' – ' + lbl : '') + (news ? ' (News-Methode)' : '') + (def ? '\n' + def.tip : '') +
      (toNum(m.risk_factor) !== null && toNum(m.risk_factor) < 0.999 ? '\nRisiko-Faktor ×' + fmt(toNum(m.risk_factor), 1) : '') +
      (st.label ? '\nStatus: ' + st.label : '') + (why ? '\n' + why : '') +
      (m.status && str(m.status) !== why ? '\nQualität: ' + m.status : '') +
      (n !== null ? '\nSchatten-Trades: ' + fmt(n, 0) + (need ? ' (nötig ' + fmt(need, 0) + ')' : '') : '') +
      (wr !== null ? '\nTrefferquote: ' + fmt(wr, 0) + ' %' : '') + (ex !== null ? '\nØ Ergebnis: ' + fmtSigned(ex, 2) + ' R (Vielfaches des Risikos)' : '');
    var lt = '';
    try { lt = learnedFor(m.model); } catch (err) { lt = ''; }
    if (lt) tip += '\n' + lt;
    var exCls = ex === null ? '' : ex > 0.0001 ? ' up' : ex < -0.0001 ? ' down' : '';
    return '<div class="mt st-' + st.key + (news ? ' news' : '') + (hot ? ' hot' : '') + '" title="' + esc(tip) + '">' +
      '<i class="mt-dot" aria-label="' + esc(st.label || '') + '"></i>' +
      '<span class="mt-name">' + esc(m.model) + '</span>' +
      (news ? '<span class="mt-news" aria-label="News-Methode">' + icon('news') + '</span>' : '') +
      (stat ? '<span class="mt-st num' + exCls + '">' + esc(stat) + '</span>' : '') + '</div>';
  }
  /* Auslöser: offener bzw. letzter Bot-Trade (Methode, Grund, Konsens) oder aktueller Kandidat */
  function triggerInfo(s, g) {
    var le = g ? objOrNull(g.last_entry) : null;
    var pos = arr(s.positions).filter(function (p) { return p && p.bot !== false && p.model && p.model !== 'Extern'; })[0] || null;
    if (le && le.model) {
      var open = !!(pos && toNum(pos.ticket) !== null && toNum(pos.ticket) === toNum(le.ticket));
      return { kind: open ? 'open' : 'last', model: str(le.model), side: str(le.side), why: str(le.why), time: le.time,
        score: toNum(le.score), conf: arr(le.confluence).map(String), opp: arr(le.opposed).map(String), rr: toNum(le.rr),
        learned: learnedNotes(le.learned) };
    }
    if (pos) return { kind: 'open', model: str(pos.model), side: str(pos.side), why: '', conf: [], opp: [] };
    if (g && g.pending) return { kind: 'pending', text: str(g.pending) };
    return null;
  }
  function triggerHTML(t) {
    if (!t) return '<div class="m-trig-empty" title="Hier steht, welche Methode den offenen bzw. letzten Bot-Trade ausgelöst hat.">Auslöser: noch kein Bot-Trade in dieser Sitzung</div>';
    if (t.kind === 'pending') return '<div class="m-trig-h"><span class="m-trig-k">Signal prüft</span><span class="m-trig-v">' + esc(t.text) + '</span></div>';
    var up = t.side === 'BUY';
    var when = t.time ? fmtClock(t.time, false) : '';
    var bits = [];
    if (t.why) bits.push(t.why);
    if (t.learned && t.learned.length) bits.push('gelernt: ' + t.learned.join(', '));
    if (t.conf && t.conf.length) bits.push('bestätigt von ' + t.conf.join(', '));
    if (t.model !== 'Manuell' && t.score !== null && t.score !== undefined) bits.push('Score ' + fmt(t.score, 2));
    if (t.rr) bits.push('CRV ' + fmt(t.rr, 1));
    return '<div class="m-trig-h"><span class="m-trig-k">' + (t.kind === 'open' ? 'Offen' : 'Zuletzt') + '</span>' +
      '<span class="side ' + (up ? 'buy' : 'sell') + '">' + (up ? '▲ KAUF' : '▼ VERKAUF') + '</span>' +
      '<b class="m-trig-m">' + esc(t.model) + '</b>' + (when ? '<span class="m-trig-meta num">' + esc(when) + '</span>' : '') + '</div>' +
      (bits.length ? '<div class="m-trig-why">' + esc(bits.join(' · ')) + '</div>' : '');
  }
  /* Stärkstes aktuelles Signal (nur, wo der Server Werte liefert) */
  function bestSignal(sc, rows) {
    var best = null;
    function take(model, dir, v) {
      v = toNum(v);
      if (v !== null && v > 0.0005 && (!best || v > best.v)) best = { model: model, dir: dir, v: v };
    }
    rows.forEach(function (m) {
      if (m.enabled === false) return;
      take(m.model, 'up', m.score_long);
      take(m.model, 'down', m.score_short);
      var def = methodDef(m.model);
      var dirOk = toNum(m.score_long) !== null || toNum(m.score_short) !== null;
      if (sc && def && def.sc && (toNum(sc[def.sc + '_long']) !== null || toNum(sc[def.sc + '_short']) !== null)) {
        take(m.model, 'up', sc[def.sc + '_long']); take(m.model, 'down', sc[def.sc + '_short']); dirOk = true;
      }
      if (!dirOk) take(m.model, '', m.score);   /* nur Stärke, ohne Richtung */
    });
    return best;
  }
  function renderSignal() {
    var s = snap(), sc = objOrNull(s.scores), g = objOrNull(s.guard);
    var min = sc ? toNum(sc.min_score) : null;
    var classic = (g && g.strategy === 'breakout') || s.strategy === 'breakout';
    var rows = methodRows(g);
    var trig = triggerInfo(s, g);
    var hotKey = trig && trig.model ? mKey(trig.model) : '';
    var html;
    if (classic && !sc && !(g && (arr(g.methods).length || arr(g.quality).length))) {
      rows = [];
      html = '<div class="q-empty">Klassischer Modus – Methoden und Qualitätskontrolle gibt es nur im adaptiven Modus.</div>';
    } else if (!rows.length) {
      html = '<div class="q-empty">' + (g ? 'Keine Methoden-Daten vom Bot.' : '—') + '</div>';
    } else html = rows.map(function (m) { return methodHTML(m, hotKey && mKey(m.model) === hotKey); }).join('');
    setHTML('s-models', html);
    var trEl = $('m-trig');
    if (trEl) {
      setHTML(trEl, triggerHTML(trig));
      setCls(trEl, 'm-trig' + (trig && trig.kind === 'open' ? ' is-open' : '') + (trig ? '' : ' is-empty'));
      trEl.title = trig && trig.model ? (trig.kind === 'open' ? 'Offener Trade' : 'Letzter Bot-Trade') + ': ' + trig.model +
        (trig.why ? '\nAuslöser: ' + trig.why : '') + (trig.conf && trig.conf.length ? '\nGleiche Richtung zeigten: ' + trig.conf.join(', ') : '') +
        (trig.opp && trig.opp.length ? '\nGegen-Signal: ' + trig.opp.join(', ') : '') +
        (trig.learned && trig.learned.length ? '\nGelernt (angewendet): ' + trig.learned.join(', ') : '') : '';
    }
    var nAct = rows.filter(function (m) { return methodState(m).key === 'live'; }).length;
    var hasLiveData = rows.some(function (m) { return !m.stopped; });
    var sumTxt = hasLiveData && rows.length ? nAct + ' von ' + rows.length + ' Methoden handeln gerade live.' : '';
    var cnt = {};
    rows.forEach(function (m) { var k = methodState(m).key; cnt[k] = (cnt[k] || 0) + 1; });
    var sumParts = [['live', 'live'], ['learn', 'lernen'], ['wait', 'warten'], ['block', 'gesperrt'], ['off', 'aus']]
      .filter(function (x) { return cnt[x[0]]; }).map(function (x) { return '<span class="ms-' + x[0] + '"><i></i>' + cnt[x[0]] + ' ' + x[1] + '</span>'; });

    /* Kopfzeile: stärkstes aktuelles Signal (Balken mit Markierung = Mindest-Signalstärke) */
    var b = sc ? bestSignal(sc, rows) : null, head = '';
    if (b) {
      var ready = min !== null && b.v >= min && b.v > 0;
      head = '<span class="s-sig' + (ready ? ' ready' : '') + '">' +
        (b.dir ? '<i class="' + b.dir + '">' + (b.dir === 'up' ? '▲' : '▼') + '</i>' : '<i></i>') + '<span class="s-sig-m">' + esc(b.model) + '</span>' +
        '<span class="sc-bar"><i class="sc-fill" style="width:' + (clamp(b.v, 0, 1) * 100).toFixed(1) + '%"></i>' +
        (min !== null ? '<i class="sc-min" style="left:' + (clamp(min, 0, 1) * 100).toFixed(1) + '%"></i>' : '') + '</span>' +
        '<span class="sc-v">' + esc(fmt(b.v, 2)) + '</span></span>';
    } else if (min !== null) head = 'Min.-Score ' + esc(fmt(min, 2));
    else if (sumTxt) head = esc(nAct + '/' + rows.length + ' live');
    setHTML('s-min', head);
    $('s-min').title = (b ? 'Stärkstes aktuelles Signal: ' + (b.dir === 'up' ? 'Kauf ' : b.dir === 'down' ? 'Verkauf ' : '') + b.model + ' ' + fmt(b.v, 2) +
      (min !== null ? ' – gehandelt wird ab ' + fmt(min, 2) + ' (Markierung im Balken, inkl. Aufschlag der Vorsichtsstufe)' : '') + '.\n' : '') +
      (min !== null && !b ? 'Mindest-Signalstärke (inkl. Aufschlag der Vorsichtsstufe).\n' : '') + sumTxt;

    /* Zustand nur, wenn er etwas sagt: gesperrt oder (noch) keine Signaldaten */
    var stEl = $('s-state'), cls = 's-state', inner = '';
    if (!sc) {
      inner = classic ? '' : (s.status === 'RUNNING' || s.status === 'PAUSED') ? 'Sammle Marktdaten …' : 'Keine Signaldaten – der Bot läuft nicht.';
    } else if (sc.blocked) { inner = 'Gesperrt: ' + esc(sc.blocked); cls += ' blocked'; }
    setHTML(stEl, inner);
    setCls(stEl, cls);
    stEl.title = inner ? stEl.textContent : '';
    show(stEl, !!inner);

    var st = objOrNull(s.stats), foot = [];
    if (hasLiveData && sumParts.length && !inner) foot.push('<span class="m-sum">' + sumParts.join('') + '</span>');
    var sk = st ? obj(st.skipped) : {};
    var keys = Object.keys(sk).filter(function (k) { return isNum(sk[k]) && sk[k] > 0; }).sort(function (a, b) { return sk[b] - sk[a]; });
    if (keys.length && !foot.length && !inner) foot.push('Ausgelassen: ' + keys.slice(0, 4).map(function (k) { return esc(k) + ' <b>' + esc(fmt(sk[k], 0)) + '</b>'; }).join(' · '));
    var fEl = $('s-foot');
    setHTML(fEl, foot.map(function (x) { return '<div>' + x + '</div>'; }).join(''));
    fEl.title = (sumTxt ? sumTxt + '\n' : '') + (keys.length ? 'Nicht gehandelte Signale und warum:\n' + keys.map(function (k) { return k + ': ' + sk[k]; }).join('\n') : '');
  }

  function renderLogStat() {
    var st = obj(snap().stats), parts = [];
    if (isNum(st.tick_rate) && st.tick_rate > 0) parts.push(fmt(st.tick_rate, 1) + ' Ticks/s');
    if (isNum(st.latency_avg_ms) && st.latency_avg_ms > 0) parts.push('Latenz Ø ' + fmt(st.latency_avg_ms, st.latency_avg_ms < 100 ? 1 : 0) + ' ms');
    setText('log-stat', parts.join(' · '));
  }

  var lastTitle = 0;
  function updateTitle() {
    var now = Date.now();
    if (now - lastTitle < 1000) return;
    lastTitle = now;
    var s = snap(), tk = s.tick;
    var st = STATUS[s.status] ? STATUS[s.status][0] : (S.connected ? '' : 'Offline');
    var px = tk && isNum(tk.bid) ? fmt(tk.bid, digits()) + ' · ' : '';
    var t = px + (st ? st + ' – ' : '') + 'Gold Scalper';
    if (document.title !== t) document.title = t;
  }

  /* ───────────────────────── Protokoll ───────────────────────── */
  var logBox = $('log'), logFollow = true, LOG_MAX = 300, logBar = $('logbar');
  var LV = { DEBUG: 'DBG', INFO: 'INF', WARNING: 'WRN', WARN: 'WRN', ERROR: 'ERR', CRITICAL: 'CRT' };
  function logTs(rec) {
    var d = parseTime(rec.ts);
    return d ? pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + ':' + pad2(d.getSeconds()) : (typeof rec.ts === 'string' ? rec.ts.slice(11, 19) : '--:--:--');
  }
  function logLine(rec) {
    rec = obj(rec);
    var lvl = String(rec.level || 'INFO').toUpperCase();
    var div = document.createElement('div');
    div.className = 'll lv-' + lvl.toLowerCase();
    var a = document.createElement('span'); a.className = 'ts'; a.textContent = logTs(rec);
    var b = document.createElement('span'); b.className = 'lv'; b.textContent = LV[lvl] || lvl.slice(0, 3);
    var c = document.createElement('span'); c.className = 'nm'; c.textContent = String(rec.name || '').split('.').pop();
    var e = document.createElement('span'); e.className = 'msg'; e.textContent = rec.msg == null ? '' : String(rec.msg);
    div.appendChild(a); div.appendChild(b); div.appendChild(c); div.appendChild(e);
    if (rec.ts) div.title = String(rec.ts);
    return div;
  }
  function setLogLast(rec) {
    var el = $('log-last');
    if (!rec) { el.innerHTML = ''; return; }
    rec = obj(rec);
    var lvl = String(rec.level || 'INFO').toLowerCase();
    el.innerHTML = '<span class="lv-' + esc(lvl) + '">' + esc(logTs(rec)) + '  ' + esc(rec.msg == null ? '' : String(rec.msg)) + '</span>';
    el.title = rec.msg == null ? '' : String(rec.msg);
  }
  function addLogs(recs, replace) {
    if (replace) logBox.innerHTML = '';
    var frag = document.createDocumentFragment();
    recs.slice(-LOG_MAX).forEach(function (r) { frag.appendChild(logLine(r)); });
    logBox.appendChild(frag);
    while (logBox.children.length > LOG_MAX) logBox.removeChild(logBox.firstChild);
    if (recs.length) setLogLast(recs[recs.length - 1]);
    else if (replace) setLogLast(null);
    if (logFollow && !logBar.classList.contains('collapsed')) logBox.scrollTop = logBox.scrollHeight;
  }
  var logIntent = 0;
  ['wheel', 'mousedown', 'touchstart', 'keydown'].forEach(function (ev) {
    logBox.addEventListener(ev, function () { logIntent = Date.now(); }, { passive: true });
  });
  logBox.addEventListener('scroll', function () {
    var atBottom = logBox.scrollHeight - logBox.scrollTop - logBox.clientHeight < 24;
    if (atBottom) logFollow = true;
    else if (Date.now() - logIntent < 1500) logFollow = false;
    else if (logFollow) logBox.scrollTop = logBox.scrollHeight;
    $('log-live').hidden = logFollow || logBar.classList.contains('collapsed');
  });
  function setLogOpen(open, save) {
    logBar.classList.toggle('collapsed', !open);
    $('log-toggle').setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) { logFollow = true; logBox.scrollTop = logBox.scrollHeight; }
    $('log-live').hidden = true;
    if (save) { try { localStorage.setItem('gs-log', open ? '1' : '0'); } catch (e) { /* egal */ } }
    chartDirty = true;
  }
  $('log-toggle').addEventListener('click', function () { setLogOpen(logBar.classList.contains('collapsed'), true); });
  $('log-last').addEventListener('click', function () { setLogOpen(true, true); });
  $('log-live').addEventListener('click', function (e) {
    e.stopPropagation();
    logFollow = true;
    logBox.scrollTop = logBox.scrollHeight;
    this.hidden = true;
  });
  $('log-clear').addEventListener('click', function (e) {
    e.stopPropagation();
    addLogs([], true);
  });
  (function () { var o = false; try { o = localStorage.getItem('gs-log') === '1'; } catch (e) { /* egal */ } setLogOpen(o, false); })();

  /* ───────────────────────── Chart (Canvas) ───────────────────────── */
  var chartDirty = true, chartQueued = false, lastChartSig = '';
  var cvChart = $('chart');
  try { var cm = localStorage.getItem('gs-chart'); if (cm === 'equity') S.chartMode = 'equity'; } catch (e) { /* egal */ }
  function setChartMode(mode) {
    S.chartMode = mode === 'equity' ? 'equity' : 'price';
    document.querySelectorAll('#ch-mode button').forEach(function (b) {
      var on = b.getAttribute('data-mode') === S.chartMode;
      b.classList.toggle('on', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    cvChart.setAttribute('aria-label', S.chartMode === 'equity' ? 'Kontoverlauf (Equity)' : 'Kurschart');
    try { localStorage.setItem('gs-chart', S.chartMode); } catch (e) { /* egal */ }
    chartDirty = true;
    scheduleChart();
  }
  document.querySelectorAll('#ch-mode button').forEach(function (b) {
    b.addEventListener('click', function () { setChartMode(b.getAttribute('data-mode')); });
  });
  setChartMode(S.chartMode);

  function histSignature(h) {
    var p = h.prices, e = h.equity, m = h.markers;
    var lp = p.length ? p[p.length - 1] : null, le = e.length ? e[e.length - 1] : null, lm = m.length ? m[m.length - 1] : null;
    return [p.length, lp && lp[0], lp && lp[1], e.length, le && le[0], le && le[1], m.length, lm && lm.t, lm && lm.kind, lm && lm.profit].join(',');
  }
  function setHistory(h) {
    h = obj(h);
    S.hist = { prices: arr(h.prices), equity: arr(h.equity), markers: arr(h.markers) };
    var sig = histSignature(S.hist);
    if (sig !== S.histSig) { S.histSig = sig; S.histVer++; scheduleChart(); }
  }
  function chartSig() {
    var s = snap(), parts = [S.chartMode, S.histVer, S.connected ? 1 : 0, s.status, document.documentElement.getAttribute('data-theme')];
    if (S.chartMode === 'price') {
      var tk = s.tick || {}, m = s.market || {};
      parts.push(tk.bid, tk.ask, m.hi, m.lo, digits());
      arr(s.positions).forEach(function (p) { if (p) parts.push(p.ticket, p.price_open, p.sl, p.tp, p.side); });
    }
    return parts.join('|');
  }
  function scheduleChart() {
    if (chartQueued) return;
    chartQueued = true;
    requestAnimationFrame(function () {
      chartQueued = false;
      if (document.hidden) { chartDirty = true; return; }
      var sig = chartSig();
      if (!chartDirty && sig === lastChartSig) return;
      chartDirty = false;
      lastChartSig = sig;
      try { if (S.chartMode === 'equity') drawEquity(); else drawPrice(); }
      catch (e) { /* Zeichnen darf nie die App stoppen */ if (window.console) console.warn(e); }
    });
  }
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden) { chartDirty = true; requestRender(); }
  });
  if (window.ResizeObserver) {
    new ResizeObserver(function () { chartDirty = true; scheduleChart(); }).observe($('chart-wrap'));
  }
  window.addEventListener('resize', function () { chartDirty = true; requestRender(); });
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(function () { colors = null; chartDirty = true; scheduleChart(); });

  function fitCanvas(cv) {
    var r = cv.getBoundingClientRect();
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    var w = Math.max(1, Math.round(r.width)), h = Math.max(1, Math.round(r.height));
    var W = Math.round(w * dpr), H = Math.round(h * dpr);
    if (cv.width !== W || cv.height !== H) { cv.width = W; cv.height = H; }
    var ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    return { ctx: ctx, w: w, h: h };
  }
  function niceStep(raw) {
    if (!(raw > 0)) return 1;
    var p = Math.pow(10, Math.floor(Math.log10(raw)));
    var n = raw / p;
    return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p;
  }
  function validPts(list) {
    return arr(list).filter(function (p) { return Array.isArray(p) && isNum(p[0]) && isNum(p[1]); });
  }
  function rgba(rgb, a) { return 'rgba(' + rgb + ',' + a + ')'; }
  function roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }
  function axisTag(ctx, C, x, y, text, fill, ink) {
    ctx.font = '600 11px ' + C.mono;
    var tw = ctx.measureText(text).width, h = 19;
    ctx.fillStyle = fill;
    roundRect(ctx, x, y - h / 2, tw + 12, h, 5);
    ctx.fill();
    ctx.fillStyle = ink;
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillText(text, x + 6, y + 0.5);
  }
  function tri(ctx, x, y, up, size) {
    ctx.beginPath();
    if (up) { ctx.moveTo(x, y - size); ctx.lineTo(x - size, y + size * 0.75); ctx.lineTo(x + size, y + size * 0.75); }
    else { ctx.moveTo(x, y + size); ctx.lineTo(x - size, y - size * 0.75); ctx.lineTo(x + size, y - size * 0.75); }
    ctx.closePath();
  }
  function centerMsg(ctx, C, x, y, title, sub, plate) {
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    if (plate) {
      ctx.font = '600 14px ' + C.font;
      var w1 = ctx.measureText(title).width;
      ctx.font = '400 12.5px ' + C.font;
      var w2 = sub ? ctx.measureText(sub).width : 0;
      var bw = Math.max(w1, w2) + 36, bh = sub ? 60 : 38;
      ctx.fillStyle = C.card;
      roundRect(ctx, x - bw / 2, y - bh / 2, bw, bh, 10);
      ctx.fill();
      ctx.strokeStyle = C.line2;
      ctx.lineWidth = 1;
      ctx.stroke();
    }
    ctx.font = '600 14px ' + C.font;
    ctx.fillStyle = C.fg;
    ctx.fillText(title, x, y - (sub ? 10 : 0));
    if (sub) {
      ctx.font = '400 12.5px ' + C.font;
      ctx.fillStyle = C.fg2;
      ctx.fillText(sub, x, y + 12);
    }
  }
  function lineThrough(ctx, pts, X, Y) {
    ctx.beginPath();
    for (var i = 0; i < pts.length; i++) { var px = X(pts[i][0]), py = Y(pts[i][1]); if (i) ctx.lineTo(px, py); else ctx.moveTo(px, py); }
  }
  /* Y-Achse: Gitterlinien + Beschriftungen (verdeckte Werte auslassen) */
  function yGrid(ctx, C, lo, hi, Y, padL, pw, decMax, tags, x0) {
    var step = niceStep((hi - lo) / 5);
    var sd = clamp(-Math.floor(Math.log10(step) + 1e-9), 0, decMax);
    if (step * Math.pow(10, sd) % 1 > 1e-6 && sd < decMax) sd++;
    ctx.lineWidth = 1;
    ctx.strokeStyle = C.line;
    var labels = [];
    for (var v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) {
      var y = Math.round(Y(v)) + 0.5;
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + pw, y); ctx.stroke();
      labels.push({ y: y, text: fmt(v, sd) });
    }
    return function drawLabels() {
      ctx.font = '400 11px ' + C.mono;
      ctx.fillStyle = C.fg2;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      labels.forEach(function (l) {
        for (var k = 0; k < tags.length; k++) if (Math.abs(tags[k].y - l.y) < 15) return;
        ctx.fillText(l.text, x0, l.y);
      });
    };
  }
  function xTimes(ctx, C, t0, t1, X, y, padL, pw, everySec, withDate) {
    ctx.font = '400 11px ' + C.font;
    ctx.fillStyle = C.fg2;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'alphabetic';
    var lastX = -1e9;
    for (var t = Math.ceil(t0 / everySec) * everySec; t <= t1; t += everySec) {
      var x = X(t);
      if (x < padL + 18 || x > padL + pw - 18 || x - lastX < 56) continue;
      var d = new Date(t * 1000);
      ctx.fillText(withDate ? pad2(d.getDate()) + '.' + pad2(d.getMonth() + 1) + '. ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes())
        : pad2(d.getHours()) + ':' + pad2(d.getMinutes()), x, y);
      lastX = x;
    }
  }
  function spreadTags(tags, top, bottom) {
    tags.sort(function (a, b) { return a.y - b.y; });
    for (var i = 1; i < tags.length; i++) if (tags[i].y - tags[i - 1].y < 21) tags[i].y = tags[i - 1].y + 21;
    for (var j = tags.length - 1; j >= 0; j--) {
      if (tags[j].y > bottom) tags[j].y = bottom;
      if (j < tags.length - 1 && tags[j + 1].y - tags[j].y < 21) tags[j].y = tags[j + 1].y - 21;
      if (tags[j].y < top) tags[j].y = top;
    }
  }

  function drawPrice() {
    if (!cvChart || cvChart.offsetParent === null) return;
    var g = fitCanvas(cvChart), ctx = g.ctx, w = g.w, h = g.h;
    if (w < 80 || h < 60) return;
    var C = getColors(), d = digits();
    var padL = 6, padR = 84, padT = 10, padB = 24;
    var pw = w - padL - padR, ph = h - padT - padB;
    var s = snap(), tk = s.tick;
    var pts = validPts(S.hist.prices);
    var nowS = Date.now() / 1000;
    /* Nur echte Live-Kurse als „live“ zeichnen – sonst (gestoppt, Fehler, keine Verbindung) gedimmt mit Hinweis */
    var liveFeed = S.connected && !!(tk && isNum(tk.bid) && isNum(tk.ask)) && ['RUNNING', 'PAUSED', 'HALTED'].indexOf(s.status) >= 0;
    var lastHistT = pts.length ? pts[pts.length - 1][0] : null;
    if (liveFeed) {
      var live = (tk.bid + tk.ask) / 2;
      var lastT = pts.length ? pts[pts.length - 1][0] : nowS;
      var t = Math.abs(nowS - lastT) < 30 ? Math.max(nowS, lastT) : lastT + 0.5;
      pts = pts.concat([[t, live]]);
    }
    var tEnd = pts.length ? pts[pts.length - 1][0] : nowS;
    pts = pts.filter(function (p) { return p[0] >= tEnd - 901; });
    /* Zeitfenster max. 15 min; bei wenig Historie wächst es ab 3 min mit */
    var win = 900;
    if (pts.length) win = clamp(Math.ceil((tEnd - pts[0][0]) / 60) * 60, 180, 900);
    var t0 = tEnd - win, winMin = Math.round(win / 60);
    function X(tt) { return padL + (tt - t0) / win * pw; }

    if (pts.length < 2) {
      ctx.strokeStyle = C.line;
      ctx.lineWidth = 1;
      for (var gy = 1; gy <= 4; gy++) { var yy = Math.round(padT + ph * gy / 5) + 0.5; ctx.beginPath(); ctx.moveTo(padL, yy); ctx.lineTo(padL + pw, yy); ctx.stroke(); }
      var st0 = s.status;
      centerMsg(ctx, C, padL + pw / 2, padT + ph / 2, S.connected ? 'Warte auf Kursdaten …' : 'Keine Verbindung',
        S.connected && (st0 === 'STOPPED' || st0 === 'ERROR') ? 'Starte den Bot, um Live-Kurse zu sehen.' : '');
      setText('ch-title-r', S.connected ? 'Mittelkurs · ' + winMin + ' Min' : '');
      return;
    }

    var lo = Infinity, hi = -Infinity;
    pts.forEach(function (p) { if (p[1] < lo) lo = p[1]; if (p[1] > hi) hi = p[1]; });
    var dataLo = lo, dataHi = hi;
    var m = s.market || {};
    var mhi = toNum(m.hi), mlo = toNum(m.lo);
    var span0 = Math.max(hi - lo, 0.5);
    if (mhi !== null && Math.abs(mhi - hi) < span0 * 2) hi = Math.max(hi, mhi);
    if (mlo !== null && Math.abs(mlo - lo) < span0 * 2) lo = Math.min(lo, mlo);
    var poss = arr(s.positions).filter(Boolean);
    poss.forEach(function (p) {
      [p.price_open, p.sl, p.tp].forEach(function (v) {
        v = toNum(v);
        if (v !== null && v > 0) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
      });
    });
    var minSpan = Math.pow(10, -d) * 40;
    if (hi - lo < minSpan) { var c = (hi + lo) / 2; hi = c + minSpan / 2; lo = c - minSpan / 2; }
    var padY = (hi - lo) * 0.08;
    hi += padY; lo -= padY;
    function Y(v) { return padT + (hi - v) / (hi - lo) * ph; }

    var tags = [];
    var drawYLabels = yGrid(ctx, C, lo, hi, Y, padL, pw, d, tags, padL + pw + 10);
    xTimes(ctx, C, t0, tEnd, X, h - 6, padL, pw, winMin <= 6 ? 60 : 180, false);

    /* Hoch/Tief des Ausbruchs-Fensters */
    function hlLine(v, label) {
      var y = Math.round(Y(v)) + 0.5;
      ctx.strokeStyle = C.fg3;
      ctx.setLineDash([3, 4]);
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + pw, y); ctx.stroke();
      ctx.setLineDash([]);
      return function () {
        ctx.font = '500 10.5px ' + C.font;
        var lw = ctx.measureText(label).width + 10, ly = label === 'Hoch' ? y - 17 : y + 3;
        ctx.fillStyle = C.card;
        roundRect(ctx, padL + 4, ly, lw, 14, 4);
        ctx.fill();
        ctx.fillStyle = C.fg2;
        ctx.textAlign = 'left';
        ctx.textBaseline = 'middle';
        ctx.fillText(label, padL + 9, ly + 7.5);
      };
    }
    var hlLabels = [];
    if (mhi !== null && mhi <= hi && mhi >= lo) hlLabels.push(hlLine(mhi, 'Hoch'));
    if (mlo !== null && mlo <= hi && mlo >= lo) hlLabels.push(hlLine(mlo, 'Tief'));

    /* Fläche + Linie (grün = gestiegen, rot = gefallen) */
    var first = pts[0][1], last = pts[pts.length - 1];
    var rising = last[1] >= first;
    var lc = !liveFeed ? C.fg3 : rising ? C.up : C.down, lrgb = !liveFeed ? hexRgb(C.fg3) : rising ? C.upRgb : C.downRgb;
    var grad = ctx.createLinearGradient(0, padT, 0, padT + ph);
    grad.addColorStop(0, rgba(lrgb, 0.18));
    grad.addColorStop(1, rgba(lrgb, 0));
    lineThrough(ctx, pts, X, Y);
    ctx.lineTo(X(last[0]), padT + ph);
    ctx.lineTo(X(pts[0][0]), padT + ph);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();
    lineThrough(ctx, pts, X, Y);
    ctx.lineJoin = 'round';
    ctx.lineCap = 'round';
    ctx.strokeStyle = lc;
    ctx.lineWidth = 1.6;
    ctx.stroke();

    hlLabels.forEach(function (f) { f(); });

    /* Offene Positionen: Einstieg / SL / TP */
    poss.forEach(function (p) {
      var buy = String(p.side || '').toUpperCase() === 'BUY';
      var lines = [
        [toNum(p.price_open), C.fg2, C.bg, [], (buy ? '▲ ' : '▼ ') + fmt(p.price_open, d)],
        [toNum(p.sl), C.down, C.onAccent, [5, 4], 'SL ' + fmt(p.sl, d)],
        [toNum(p.tp), C.up, C.onAccent, [5, 4], 'TP ' + fmt(p.tp, d)]
      ];
      lines.forEach(function (L) {
        if (L[0] === null || L[0] <= 0) return;
        var y = Math.round(Y(L[0])) + 0.5;
        ctx.strokeStyle = L[1];
        ctx.lineWidth = 1;
        ctx.setLineDash(L[3]);
        ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + pw, y); ctx.stroke();
        ctx.setLineDash([]);
        tags.push({ y: y, text: L[4], fill: L[1], ink: L[2] });
      });
    });

    /* Trade-Marker */
    arr(S.hist.markers).forEach(function (mkr) {
      if (!mkr || !isNum(mkr.t) || mkr.t < t0 || mkr.t > tEnd + 5) return;
      var price = toNum(mkr.price);
      if (price === null || price <= 0) {
        var near = null;
        for (var i = 0; i < pts.length; i++) { if (pts[i][0] >= mkr.t) { near = pts[i][1]; break; } }
        price = near;
      }
      if (price === null) return;
      var mx = X(mkr.t), my = Y(price);
      var buy = String(mkr.side || '').toUpperCase() === 'BUY';
      if (mkr.kind === 'close') {
        var pr = toNum(mkr.profit);
        var col = pr > 0 ? C.up : pr < 0 ? C.down : C.fg2;
        ctx.beginPath(); ctx.arc(mx, my, 4.5, 0, Math.PI * 2);
        ctx.fillStyle = col; ctx.fill();
        ctx.lineWidth = 2; ctx.strokeStyle = C.card; ctx.stroke();
        if (pr !== null) {
          var plTxt = fmtSigned(pr, 2);
          ctx.font = '600 10.5px ' + C.mono;
          var plW = ctx.measureText(plTxt).width + 10;
          var ly = my - 20;
          if (ly < padT + 2) ly = my + 9;
          ctx.fillStyle = C.card;
          roundRect(ctx, mx - plW / 2, ly, plW, 16, 4);
          ctx.fill();
          ctx.lineWidth = 1; ctx.strokeStyle = col; ctx.stroke();
          ctx.fillStyle = pr > 0 ? C.upInk : pr < 0 ? C.downInk : C.fg2;
          ctx.textAlign = 'center';
          ctx.textBaseline = 'middle';
          ctx.fillText(plTxt, mx, ly + 8.5);
        }
      } else {
        ctx.fillStyle = buy ? C.up : C.down;
        tri(ctx, mx, buy ? my + 12 : my - 12, buy, 6);
        ctx.fill();
        ctx.lineWidth = 1.5; ctx.strokeStyle = C.card; ctx.stroke();
      }
    });

    /* Letzter Kurs */
    var lx = X(last[0]), ly2 = Y(last[1]);
    ctx.strokeStyle = rgba(lrgb, 0.6);
    ctx.lineWidth = 1;
    ctx.setLineDash([2, 3]);
    ctx.beginPath(); ctx.moveTo(lx, Math.round(ly2) + 0.5); ctx.lineTo(padL + pw, Math.round(ly2) + 0.5); ctx.stroke();
    ctx.setLineDash([]);
    ctx.beginPath(); ctx.arc(lx, ly2, 3.5, 0, Math.PI * 2);
    ctx.fillStyle = lc; ctx.fill();
    ctx.lineWidth = 2; ctx.strokeStyle = C.card; ctx.stroke();
    tags.push({ y: ly2, text: fmt(last[1], d), fill: liveFeed ? lc : C.line2, ink: liveFeed ? C.onAccent : C.fg2, main: true });

    spreadTags(tags, padT + 9, padT + ph);
    drawYLabels();
    tags.forEach(function (tg) { axisTag(ctx, C, padL + pw + 4, tg.y, tg.text, tg.fill, tg.ink); });

    var rgK = m.regime ? String(m.regime).toUpperCase() : '';
    setText('ch-title-r', (rgK ? (REGIMES[rgK] || rgK) + '  ·  ' : '') + 'H ' + fmt(dataHi, d) + '  ·  T ' + fmt(dataLo, d) + '  ·  ' + winMin + ' Min');
    $('ch-title-r').title = 'Marktphase, Hoch/Tief im Fenster' + (isNum(m.atr) ? '\nATR (1 Min): ' + fmt(m.atr, 2) : '') + (isNum(m.er) ? ' · Effizienz: ' + fmt(m.er, 2) : '') +
      (mhi !== null && mlo !== null ? '\nAusbruchs-Fenster: ' + fmt(mlo, d) + ' – ' + fmt(mhi, d) : '');

    if (!liveFeed) {
      /* Alte Kurse nicht als live ausgeben: Plotfläche abdecken + Hinweis mit Datenstand */
      ctx.fillStyle = rgba(C.cardRgb, 0.55);
      ctx.fillRect(0, 0, padL + pw + 1, padT + ph + 1);
      var st = s.status;
      var why = !S.connected ? 'Keine Verbindung zum Bot' : st === 'STOPPED' ? 'Der Bot ist gestoppt – „Start“ drücken'
        : st === 'ERROR' ? 'Verbindungsfehler – siehe Protokoll' : st === 'STARTING' ? 'Der Bot startet …' : 'Keine aktuellen Kurse';
      var stand = '';
      if (lastHistT) { var ld = new Date(lastHistT * 1000); stand = ' · Stand ' + pad2(ld.getHours()) + ':' + pad2(ld.getMinutes()); }
      centerMsg(ctx, C, padL + pw / 2, padT + ph / 2, 'Keine Live-Kurse' + stand, why, true);
    }
  }

  function drawEquity() {
    if (!cvChart || cvChart.offsetParent === null) return;
    var g = fitCanvas(cvChart), ctx = g.ctx, w = g.w, h = g.h;
    if (w < 80 || h < 60) return;
    var C = getColors();
    var pts = validPts(S.hist.equity);
    var padL = 6, padR = 84, padT = 10, padB = 24;
    var pw = w - padL - padR, ph = h - padT - padB;
    if (pts.length < 2) {
      ctx.strokeStyle = C.line;
      ctx.lineWidth = 1;
      for (var gy = 1; gy <= 4; gy++) { var yy = Math.round(padT + ph * gy / 5) + 0.5; ctx.beginPath(); ctx.moveTo(padL, yy); ctx.lineTo(padL + pw, yy); ctx.stroke(); }
      centerMsg(ctx, C, padL + pw / 2, padT + ph / 2, 'Noch kein Kontoverlauf', 'Die Equity wird alle 10 Sekunden aufgezeichnet, solange der Bot läuft.');
      setText('ch-title-r', '');
      return;
    }
    /* auf Pixelbreite verdichten */
    var step = Math.max(1, Math.floor(pts.length / Math.max(60, pw)));
    var dp = [];
    for (var i = 0; i < pts.length; i += step) dp.push(pts[i]);
    if (dp[dp.length - 1] !== pts[pts.length - 1]) dp.push(pts[pts.length - 1]);
    var t0 = dp[0][0], t1 = dp[dp.length - 1][0];
    var lo = Infinity, hi = -Infinity;
    dp.forEach(function (p) { lo = Math.min(lo, p[1]); hi = Math.max(hi, p[1]); });
    var dLo = lo, dHi = hi;
    if (hi - lo < 1) { var c = (hi + lo) / 2; hi = c + 0.5; lo = c - 0.5; }
    var py = (hi - lo) * 0.08;
    hi += py; lo -= py;
    function X(t) { return padL + (t1 === t0 ? pw : (t - t0) / (t1 - t0) * pw); }
    function Y(v) { return padT + (hi - v) / (hi - lo) * ph; }
    var tags = [];
    var drawYLabels = yGrid(ctx, C, lo, hi, Y, padL, pw, 2, tags, padL + pw + 10);
    var span = t1 - t0;
    var every = span > 2 * 86400 ? 21600 : span > 6 * 3600 ? 3600 : span > 3600 ? 900 : span > 900 ? 300 : 60;
    xTimes(ctx, C, t0, t1, X, h - 6, padL, pw, every, span > 86400);
    var upTrend = dp[dp.length - 1][1] >= dp[0][1];
    var lc = upTrend ? C.up : C.down, rgb = upTrend ? C.upRgb : C.downRgb;
    var grad = ctx.createLinearGradient(0, padT, 0, padT + ph);
    grad.addColorStop(0, rgba(rgb, 0.18));
    grad.addColorStop(1, rgba(rgb, 0));
    lineThrough(ctx, dp, X, Y);
    ctx.lineTo(X(t1), padT + ph); ctx.lineTo(X(t0), padT + ph); ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();
    lineThrough(ctx, dp, X, Y);
    ctx.lineJoin = 'round';
    ctx.strokeStyle = lc;
    ctx.lineWidth = 1.6;
    ctx.stroke();
    var lastV = dp[dp.length - 1][1];
    ctx.beginPath(); ctx.arc(X(t1), Y(lastV), 3.5, 0, Math.PI * 2);
    ctx.fillStyle = lc; ctx.fill();
    ctx.lineWidth = 2; ctx.strokeStyle = C.card; ctx.stroke();
    tags.push({ y: Y(lastV), text: fmt(lastV, 2), fill: lc, ink: C.onAccent });
    spreadTags(tags, padT + 9, padT + ph);
    drawYLabels();
    tags.forEach(function (tg) { axisTag(ctx, C, padL + pw + 4, tg.y, tg.text, tg.fill, tg.ink); });
    var spanTxt = span >= 86400 ? fmt(span / 86400, 1) + ' Tage' : span >= 3600 ? fmt(span / 3600, 1) + ' Std' : fmt(span / 60, 0) + ' Min';
    var chg = dp[dp.length - 1][1] - dp[0][1];
    setText('ch-title-r', 'Max ' + fmt(dHi, 2) + '  ·  Min ' + fmt(dLo, 2) + '  ·  ' + fmtSigned(chg, 2) + curSfx() + '  ·  ' + spanTxt);
  }

  /* ───────────────────────── Overlay (Verbindung / Beenden) ───────────────────────── */
  var nextTry = 0, attempt = 0, overlayMode = null, pageStart = Date.now();
  function showOverlay(mode) {
    var ov = $('overlay');
    overlayMode = mode || null;
    if (!mode) { ov.hidden = true; return; }
    ov.hidden = false;
    ov.classList.toggle('quit', mode === 'quit');
    if (mode === 'quit') {
      setText('ov-title', 'Gold Scalper ist beendet');
      setText('ov-info', 'Der Bot ist gestoppt. Du kannst dieses Fenster jetzt schließen.');
      setHTML('ov-hint', 'Neu starten: „Gold Scalper“ auf dem Schreibtisch doppelklicken.<br>Offene Positionen bleiben durch Stop-Loss und Take-Profit beim Broker geschützt.');
      return;
    }
    setText('ov-title', S.everConnected ? 'Verbindung zum Bot unterbrochen' : 'Verbinde mit dem Bot …');
    overlayInfo();
  }
  function overlayInfo() {
    if (overlayMode !== 'lost') return;
    var secs = Math.max(0, Math.ceil((nextTry - Date.now()) / 1000));
    setText('ov-info', attempt ? 'Versuch ' + attempt + (secs ? ' · nächster in ' + secs + ' s' : ' · verbinde …') : 'Verbinde …');
  }

  /* Sekundentakt: Countdowns (News, Pause) und „verzögert“-Anzeige aktuell halten, auch ohne neue Daten */
  setInterval(function () {
    overlayInfo();
    if (document.hidden) return;
    if (!S.connected || Date.now() - S.lastState > 1500) requestRender();
  }, 1000);

  /* ───────────────────────── WebSocket ───────────────────────── */
  var ws = null, reconnectTimer = null, lastMsg = 0;
  function wsUrl() {
    return (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws?token=' + encodeURIComponent(TOKEN);
  }
  function connect() {
    if (S.quitting) return;
    clearTimeout(reconnectTimer);
    var sock;
    try { sock = new WebSocket(wsUrl()); } catch (e) { scheduleReconnect(); return; }
    ws = sock;
    sock.onopen = function () { lastMsg = Date.now(); };
    sock.onmessage = function (ev) {
      if (sock !== ws) return;
      lastMsg = Date.now();
      var msg;
      try { msg = JSON.parse(ev.data); } catch (e) { return; }
      try { handle(msg); } catch (e) { if (window.console) console.warn('Nachricht nicht verarbeitet', e); }
    };
    sock.onclose = function () {
      if (sock !== ws) return;
      ws = null;
      var was = S.connected;
      S.connected = false;
      if (was) { render(); Sound.play('error'); }
      scheduleReconnect();
    };
    sock.onerror = function () { /* onclose folgt */ };
  }
  function scheduleReconnect() {
    if (S.quitting) return;
    clearTimeout(reconnectTimer);
    attempt++;
    var delay = Math.min(10000, 600 * Math.pow(2, Math.min(attempt - 1, 5))) * (0.85 + Math.random() * 0.3);
    if (attempt === 1) delay = 400;
    nextTry = Date.now() + delay;
    /* Beim allerersten Laden nicht sofort ein Overlay aufblitzen lassen */
    var grace = S.everConnected ? 0 : Math.max(0, 1500 - (Date.now() - pageStart));
    if (!grace) showOverlay('lost');
    else setTimeout(function () { if (!S.connected && !S.quitting) showOverlay('lost'); }, grace);
    reconnectTimer = setTimeout(function () {
      refreshToken().then(connect, connect);
    }, delay);
  }
  setInterval(function () {
    if (ws && ws.readyState === 1) {
      if (Date.now() - lastMsg > 12000) { try { ws.close(); } catch (e) { /* egal */ } return; }
      try { ws.send('{"type":"ping"}'); } catch (e) { /* egal */ }
    }
  }, 10000);

  function markConnected() {
    S.connected = true;
    S.everConnected = true;
    attempt = 0;
    showOverlay(null);
  }
  function handle(msg) {
    var type = msg && msg.type, data = msg ? msg.data : null;
    if (type === 'hello') {
      data = obj(data);
      var first = !S.everConnected;
      markConnected();
      S.snap = data.snapshot && typeof data.snapshot === 'object' ? data.snapshot : null;
      S.lastState = Date.now();
      setHistory(data.history);
      if (arr(data.schema).length) S.schema = data.schema;
      if (arr(data.groups).length) S.groups = data.groups.map(String);
      if (data.settings) S.settings = normSettings(data.settings);
      addLogs(arr(data.logs), true);
      S.seenClosed = null;
      chartDirty = true;
      render();
      if (!first) toast('Verbunden', 'Die Verbindung zum Bot ist wieder da.', 'up', 3500);
      return;
    }
    if (!S.connected) markConnected();
    if (type === 'state') {
      S.snap = data && typeof data === 'object' ? data : null;
      S.lastState = Date.now();
      requestRender();
    } else if (type === 'chart') {
      setHistory(data);
    } else if (type === 'log') {
      if (data) addLogs([data], false);
    } else if (type === 'event') {
      onEvent(obj(data));
    } else if (type === 'settings') {
      if (data) {
        S.settings = normSettings(data.settings || data);
        if (arr(data.schema).length) S.schema = data.schema;
        requestRender();
      }
    }
  }

  /* Gleicher Fehler (z. B. alle 15 s „neuer Versuch“, während MT5 aus ist) → Alarm höchstens alle 5 min */
  var lastAlarm = { key: '', t: 0 };
  function alarmLimited(text) {
    var key = String(text || '').replace(/\d+/g, '#');
    var now = Date.now();
    if (key === lastAlarm.key && now - lastAlarm.t < 300000) return;
    lastAlarm = { key: key, t: now };
    Sound.play('alarm');
  }

  function onEvent(ev) {
    var kind = String(ev.kind || 'info').toLowerCase();
    var text = ev.text || ev.message || ev.msg || '';
    var pr = toNum(ev.profit);
    if (pr === null && ev.trade) pr = toNum(ev.trade.profit);
    if (pr === null && kind === 'close' && text) {
      var mm = /([+\-−])\s?(\d+(?:[.,]\d+)?)/.exec(text);
      if (mm) pr = (mm[1] === '+' ? 1 : -1) * Number(mm[2].replace(',', '.'));
    }
    switch (kind) {
      case 'open':
        toast('Position eröffnet', text || 'Neue Position.', '', 7000);
        Sound.play('open');
        break;
      case 'close':
        toast('Position geschlossen', text || 'Position geschlossen.', pr > 0 ? 'up' : pr < 0 ? 'down' : '', 8000);
        Sound.play(pr > 0 ? 'win' : pr < 0 ? 'loss' : 'info');
        break;
      case 'halt':
        toast('Handel angehalten', text, 'warn', 15000);
        Sound.play('alarm');
        break;
      case 'error':
        toast('Fehler', text, 'down', 15000);
        alarmLimited(text);
        break;
      case 'timestop':
        toast('Zeit-Stopp', text, '', 7000);
        Sound.play('info');
        break;
      case 'news':
        toast('News', text, /stopp/i.test(text) ? 'down' : 'warn', 9000);
        Sound.play('info');
        break;
      case 'guard':
        toast('Schutz', text, 'warn', 9000);
        Sound.play('info');
        break;
      case 'status':
        /* Statuswechsel stehen bereits in Kopfzeile und Steuerung – nur Fehler/Halt als Meldung */
        break;
      default:
        if (text) { toast('Info', text, '', 6000); Sound.play('info'); }
    }
  }

  /* ───────────────────────── Nur EIN aktives Fenster ─────────────────────────
     Jeder Doppelklick auf die App öffnet ein neues Fenster. Das neue meldet sich hier; ältere
     Fenster schließen sich (bzw. schalten ihre Töne stumm), damit Töne nicht doppelt kommen. */
  (function singleWindow() {
    if (typeof BroadcastChannel !== 'function') return;
    var me = Date.now().toString(36) + Math.random().toString(36).slice(2);
    var bc;
    try { bc = new BroadcastChannel('gold-scalper-window'); } catch (e) { return; }
    var supersededBy = null;
    bc.onmessage = function (ev) {
      var m = ev && ev.data;
      if (!m || m.id === me) return;
      if (m.type === 'bye' && supersededBy && m.id === supersededBy) {
        /* das neuere Fenster wurde geschlossen → dieses übernimmt wieder (Töne an) */
        supersededBy = null;
        Sound.muted = false;
        return;
      }
      if (m.type !== 'hello' || supersededBy) return;
      supersededBy = m.id;
      Sound.muted = true;
      /* App-Fenster (--app) ohne Verlauf lassen sich schließen; offene Dialoge (z. B. Einstellungen) nie wegwerfen */
      if (!modals.length && history.length <= 1) {
        try { window.close(); } catch (e) { /* egal */ }
      }
      setTimeout(function () {
        toast('Neues Fenster', 'Gold Scalper wurde in einem neuen Fenster geöffnet – hier sind die Töne aus. ' +
          'Dieses Fenster kannst du schließen.', 'warn', 15000);
      }, 300);
    };
    try { bc.postMessage({ type: 'hello', id: me }); } catch (e) { /* egal */ }
    window.addEventListener('pagehide', function () {
      if (supersededBy) return;
      try { bc.postMessage({ type: 'bye', id: me }); } catch (e) { /* egal */ }
    });
  })();

  /* ───────────────────────── Start ───────────────────────── */
  render();
  connect();
})();
