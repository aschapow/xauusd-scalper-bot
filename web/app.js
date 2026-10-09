/* ═══════════════════════════════════════════════════════════════════════
   GOLD SCALPER – Oldschool Trading Terminal (Frontend)
   Reines JavaScript, keine Bibliotheken. Spricht mit app_server.py über
   REST (POST mit Header X-Token) und WebSocket (/ws?token=…).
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
    var t = String(raw == null ? '' : raw).trim().replace(/[\s\u00a0\u202f']/g, '');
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
    if (typeof v === 'string') return /^(1|true|yes|y|on|ja)$/i.test(v.trim());
    return false;
  }
  function arr(v) { return Array.isArray(v) ? v : []; }
  function obj(v) { return v && typeof v === 'object' && !Array.isArray(v) ? v : {}; }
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
  function setCls(el, cls, on) {
    if (typeof el === 'string') el = $(el);
    if (el) el.classList.toggle(cls, !!on);
  }
  function signCls(el, v) {
    if (typeof el === 'string') el = $(el);
    if (!el) return;
    v = toNum(v);
    el.classList.toggle('up', v !== null && v > 0);
    el.classList.toggle('down', v !== null && v < 0);
  }
  function mk(tag, cls, html) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (html != null) e.innerHTML = html;
    return e;
  }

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
  function fmtUptime(sec) {
    sec = toNum(sec);
    if (sec === null || sec < 0) return '—';
    sec = Math.floor(sec);
    var d = Math.floor(sec / 86400);
    var rest = sec % 86400;
    var t = pad2(Math.floor(rest / 3600)) + ':' + pad2(Math.floor(rest % 3600 / 60)) + ':' + pad2(rest % 60);
    return d ? d + 'T ' + t : t;
  }
  function parseTime(iso) {
    if (iso == null || iso === '') return null;
    var d = isNum(iso) ? new Date(iso > 1e12 ? iso : iso * 1000) : new Date(iso);
    return isNaN(d.getTime()) ? null : d;
  }
  function fmtClock(iso, withSec) {
    var d = parseTime(iso);
    if (!d) return typeof iso === 'string' ? iso.slice(11, 19) || '—' : '—';
    var t = pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + (withSec ? ':' + pad2(d.getSeconds()) : '');
    var now = new Date();
    if (d.toDateString() !== now.toDateString()) t = pad2(d.getDate()) + '.' + pad2(d.getMonth() + 1) + '. ' + t;
    return t;
  }
  function fmtSymbol(sym) {
    if (!sym || typeof sym !== 'string') return 'XAU/USD';
    var m = /^([A-Z]{3})([A-Z]{3})(.*)$/.exec(sym.toUpperCase());
    return m ? m[1] + '/' + m[2] + m[3] : sym.toUpperCase();
  }

  /* ───────────────────────── Zustand ───────────────────────── */
  var S = {
    snap: null,
    hist: { prices: [], equity: [], markers: [] },
    schema: [],
    settings: { env: {}, app: {} },
    connected: false,
    everConnected: false,
    quitting: false,
    preview: null,          // Live-Vorschau aus dem Setup (theme/crt/sounds)
    lastState: 0,
    busy: {},
    seenClosed: null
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
    else if (!lastCurrency) { var c0 = arr(snap().closed)[0]; if (c0 && c0.currency) lastCurrency = String(c0.currency); }
    return lastCurrency;
  }
  function curSfx() { var c = currency(); return c ? ' ' + c : ''; }
  function botPositions() { return arr(snap().positions).filter(function (p) { return p && p.bot !== false; }); }

  var STATUS = {
    RUNNING: ['LÄUFT', 'green', false],
    PAUSED: ['PAUSIERT', 'yellow', false],
    STARTING: ['STARTET …', 'yellow', true],
    STOPPED: ['GESTOPPT', 'red', false],
    HALTED: ['ANGEHALTEN', 'red', true],
    ERROR: ['FEHLER', 'red', true]
  };
  var BACKENDS = { socket: 'MT5-BRÜCKE', sim: 'SIMULATOR', auto: 'AUTO', native: 'MT5', mt5linux: 'MT5 (LINUX)' };
  var STRATS = { adaptive: 'ADAPTIV', breakout: 'BREAKOUT' };
  var REGIMES = { TREND: 'TREND', RANGE: 'SEITWÄRTS', NEUTRAL: 'NEUTRAL' };
  var LAMPS = { ASIA: ['clk-tokyo'], LONDON: ['clk-london'], OVERLAP: ['clk-london', 'clk-ny'], NY: ['clk-ny'] };

  /* ───────────────────────── Töne (WebAudio, Rechteck-Welle) ───────────────────────── */
  var Sound = {
    ctx: null, master: null, enabled: true, muted: false,
    unlock: function () {
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      try {
        if (!this.ctx) {
          this.ctx = new AC();
          this.master = this.ctx.createGain();
          this.master.gain.value = 0.06;
          this.master.connect(this.ctx.destination);
        }
        if (this.ctx.state === 'suspended') this.ctx.resume().catch(function () {});
      } catch (e) { this.ctx = null; }
    },
    tone: function (f, at, dur, type, vol, slide) {
      var c = this.ctx, t0 = c.currentTime + at;
      var o = c.createOscillator(), g = c.createGain();
      o.type = type || 'square';
      o.frequency.setValueAtTime(f, t0);
      if (slide) o.frequency.exponentialRampToValueAtTime(slide, t0 + dur);
      g.gain.setValueAtTime(0.0001, t0);
      g.gain.exponentialRampToValueAtTime(vol || 1, t0 + 0.006);
      g.gain.setValueAtTime(vol || 1, t0 + Math.max(0.01, dur - 0.03));
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
      o.connect(g); g.connect(this.master);
      o.start(t0); o.stop(t0 + dur + 0.02);
    },
    play: function (name) {
      if (!this.enabled || this.muted || !this.ctx || this.ctx.state !== 'running') return;
      var self = this;
      try {
        switch (name) {
          case 'open': self.tone(660, 0, 0.09); self.tone(990, 0.11, 0.13); break;
          case 'win': [523, 659, 784, 1047].forEach(function (f, i) { self.tone(f, i * 0.075, i === 3 ? 0.22 : 0.07); }); break;
          case 'loss': self.tone(150, 0, 0.42, 'square', 1, 70); self.tone(156, 0, 0.42, 'square', 0.6, 74); break;
          case 'alarm': for (var i = 0; i < 6; i++) self.tone(i % 2 ? 620 : 930, i * 0.14, 0.12); break;
          case 'info': self.tone(1320, 0, 0.06, 'square', 0.6); break;
          case 'error': self.tone(220, 0, 0.12); self.tone(165, 0.14, 0.2); break;
          case 'click': self.tone(1900, 0, 0.018, 'square', 0.25); break;
          case 'boot': self.tone(440, 0, 0.05, 'square', 0.4); self.tone(880, 0.06, 0.07, 'square', 0.4); break;
        }
      } catch (e) { /* Audio ist optional */ }
    }
  };
  function unlockAudio() { Sound.unlock(); }
  window.addEventListener('pointerdown', unlockAudio, true);
  window.addEventListener('keydown', unlockAudio, true);

  /* ───────────────────────── Darstellung / Theme ───────────────────────── */
  var THEMES = ['green', 'amber', 'blue'];
  var colors = null;
  function appPrefs() {
    var a = Object.assign({}, obj(S.settings.app), obj(snap().app));
    if (S.preview) Object.assign(a, S.preview);
    return a;
  }
  function applyPrefs() {
    var a = appPrefs();
    var theme = THEMES.indexOf(a.theme) >= 0 ? a.theme : 'green';
    var root = document.documentElement;
    if (root.getAttribute('data-theme') !== theme) {
      root.setAttribute('data-theme', theme);
      colors = null;
      chartDirty = true;
      try { localStorage.setItem('gs-theme', theme); } catch (e) { /* egal */ }
    }
    var crt = a.crt_effects === undefined ? true : toBool(a.crt_effects);
    if (document.body.classList.contains('crt') !== crt) {
      document.body.classList.toggle('crt', crt);
      chartDirty = true;
      try { localStorage.setItem('gs-crt', crt ? '1' : '0'); } catch (e) { /* egal */ }
    }
    Sound.enabled = a.sounds === undefined ? true : toBool(a.sounds);
    setText('menu-sound', Sound.enabled ? 'TÖNE AUS' : 'TÖNE AN');
    setText('fk-sound', Sound.enabled ? 'TON: AN' : 'TON: AUS');
    var fk = document.querySelector('#fkeys [data-act="sound"]');
    if (fk) fk.classList.toggle('fk-on', Sound.enabled);
  }
  (function restoreTheme() {
    try {
      var t = localStorage.getItem('gs-theme');
      if (THEMES.indexOf(t) >= 0) document.documentElement.setAttribute('data-theme', t);
      if (localStorage.getItem('gs-crt') === '0') document.body.classList.remove('crt');
    } catch (e) { /* egal */ }
  })();

  function getColors() {
    if (colors) return colors;
    var cs = getComputedStyle(document.documentElement);
    function v(n) { return cs.getPropertyValue(n).trim(); }
    colors = {
      bg: v('--bg'), fg: v('--fg'), fgHi: v('--fg-hi'), fgMid: v('--fg-mid'), fgDim: v('--fg-dim'), fgFaint: v('--fg-faint'),
      line: v('--line'), up: v('--up'), down: v('--down'), warn: v('--warn'), ink: v('--ink'),
      fgRgb: v('--fg-rgb'), upRgb: v('--up-rgb'), downRgb: v('--down-rgb'), warnRgb: v('--warn-rgb'),
      font: getComputedStyle(document.body).fontFamily
    };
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
      pad2(now.getMinutes()) + ':' + pad2(now.getSeconds()) + '</span></div><div class="t-text">' + esc(text || '') + '</div>';
    var gone = false;
    function close() {
      if (gone) return;
      gone = true;
      t.classList.add('out');
      setTimeout(function () { if (t.parentNode) t.parentNode.removeChild(t); }, 230);
    }
    t.addEventListener('click', close);
    box.appendChild(t);
    while (box.children.length > 4) box.removeChild(box.firstChild);
    setTimeout(close, ms || 6500);
  }
  function flash() {
    document.body.classList.add('flash');
    setTimeout(function () { document.body.classList.remove('flash'); }, 120);
  }

  /* ───────────────────────── Dialoge ───────────────────────── */
  var modals = [];
  function topModal() { return modals.length ? modals[modals.length - 1] : null; }
  function findModal(name) { for (var i = 0; i < modals.length; i++) if (modals[i].name === name) return modals[i]; return null; }

  /* opts: name, cls, title, body (Node|String), actions: [{label, cls, value, onClick}], onKey, onCancel */
  function openModal(opts) {
    closeMenu();
    var bg = mk('div', 'modal-bg');
    var m = mk('div', 'modal ' + (opts.cls || ''));
    m.setAttribute('role', 'dialog');
    m.setAttribute('aria-modal', 'true');
    var head = mk('div', 'modal-title');
    head.appendChild(mk('span', '', esc(opts.title || '')));
    var x = mk('button', 'x', 'ESC ×');
    x.type = 'button';
    x.title = 'Schließen (Esc)';
    head.appendChild(x);
    m.appendChild(head);
    var body = mk('div', 'modal-body');
    if (typeof opts.body === 'string') body.innerHTML = opts.body; else if (opts.body) body.appendChild(opts.body);
    if (opts.bodyCls) body.className += ' ' + opts.bodyCls;
    m.appendChild(body);
    if (opts.extra) m.appendChild(opts.extra);
    var acts = null;
    if (opts.actionsNode) {
      m.appendChild(opts.actionsNode);
    } else if (opts.actions && opts.actions.length) {
      acts = mk('div', 'modal-actions');
      opts.actions.forEach(function (a) {
        var b = mk('button', 'btn ' + (a.cls || ''), a.label);
        b.type = 'button';
        b.addEventListener('click', function () { Sound.play('click'); if (a.onClick) a.onClick(api); else api.close(a.value); });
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
    var f = Array.prototype.filter.call(m.el.querySelectorAll('button, input, select, textarea, [tabindex]:not([tabindex="-1"])'),
      function (n) { return !n.disabled && n.offsetParent !== null; });
    if (!f.length) return;
    var first = f[0], last = f[f.length - 1];
    if (e.shiftKey && (document.activeElement === first || !m.el.contains(document.activeElement))) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && (document.activeElement === last || !m.el.contains(document.activeElement))) { e.preventDefault(); first.focus(); }
  }

  /* Bestätigungsdialog im Retro-Stil → Promise<boolean> */
  function confirmBox(o) {
    return new Promise(function (resolve) {
      var done = false;
      function fin(v) { if (!done) { done = true; resolve(!!v); } }
      openModal({
        name: 'confirm', cls: 'confirm ' + (o.kind || ''), title: o.title || 'BESTÄTIGUNG',
        body: '<div class="confirm-icon">' + esc(o.icon || '?') + '</div><div class="confirm-text">' + o.html + '</div>',
        actions: [
          { label: o.cancelLabel || '<u>N</u>EIN, ABBRECHEN', value: false, focus: !!o.focusCancel },
          { label: o.okLabel || '<u>J</u>A, AUSFÜHREN', value: true, cls: 'primary ' + (o.okCls || ''), focus: !o.focusCancel }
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
      if (r.message && !quietOk) toast(okTitle || 'OK', r.message, 'up', 4500);
      return r;
    } catch (e) {
      toast('FEHLER', e.message, 'down', 9000);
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
    start: function () { return run('start', '/api/bot/start', {}, 'START'); },
    pause: function () {
      var p = isPaused();
      return run('pause', '/api/bot/pause', { paused: !p }, p ? 'WEITER' : 'PAUSE');
    },
    stop: async function () {
      var n = botPositions().length;
      if (n) {
        var closeOnExit = toBool(obj(S.settings.env).CLOSE_ON_EXIT);
        var ok = await confirmBox({
          title: 'BOT STOPPEN', icon: '■', kind: 'warn',
          html: '<p>Bot wirklich stoppen?</p><p class="dim">' + n + ' offene Position(en). ' +
            (closeOnExit ? 'Laut Einstellung „Beim Stoppen schließen“ werden sie dabei geschlossen.'
              : 'Sie bleiben offen und sind durch Stop-Loss und Take-Profit beim Broker geschützt.') + '</p>',
          okLabel: '<u>J</u>A, STOPPEN'
        });
        if (!ok) return;
      }
      return run('stop', '/api/bot/stop', {}, 'STOP');
    },
    buy: function () { return manualTrade('BUY'); },
    sell: function () { return manualTrade('SELL'); },
    panic: async function () {
      var n = botPositions().length;
      var ok = await confirmBox({
        title: '!!! PANIK !!!', icon: '!', kind: 'danger', okCls: 'danger', focusCancel: true,
        html: '<p><b>Bot sofort pausieren und ' + (n ? 'alle ' + n + ' Bot-Position(en)' : 'alle Bot-Positionen') +
          ' zum Marktpreis schließen?</b></p><p class="dim">Danach eröffnet der Bot keine neuen Trades, bis du WEITER (F6) drückst.</p>',
        okLabel: '<u>J</u>A, ALLES SCHLIESSEN'
      });
      if (!ok) return;
      Sound.play('alarm');
      return run('panic', '/api/bot/panic', {}, 'PANIK');
    },
    quit: doQuit
  };

  /* Warum eine Taste gerade nichts tut (F-Taste / ⌥-Kürzel bei gesperrter Aktion) */
  function whyNot(act) {
    var s = snap(), st = s.status;
    if (!S.connected) return 'Keine Verbindung zum Bot-Server – bitte kurz warten.';
    if (S.busy[act] || ((act === 'buy' || act === 'sell') && S.busy.trade)) return 'Wird gerade ausgeführt …';
    var name = { start: 'START', stop: 'STOP', pause: 'PAUSE', buy: 'KAUF', sell: 'VERKAUF', panic: 'PANIK' }[act] || 'Diese Aktion';
    if (act === 'start') return st === 'STARTING' ? 'Bot startet bereits …' : 'Bot läuft bereits (F7 = Stop).';
    if (act === 'stop') return 'Bot läuft nicht – STOP ist nicht nötig.';
    if (st === 'HALTED' && (act === 'buy' || act === 'sell' || act === 'pause'))
      return name + ' nicht möglich – Handel ist angehalten' + (s.halted_reason ? ': ' + s.halted_reason : '') + '.';
    if (act === 'pause' || act === 'buy' || act === 'sell') {
      if (st !== 'RUNNING' && st !== 'PAUSED') return name + ' nicht möglich – Bot läuft nicht (F5 = Start).';
      return name + ' nicht möglich – noch kein aktueller Kurs.';
    }
    if (act === 'panic') return 'PANIK nicht nötig – Bot läuft nicht und es sind keine Bot-Positionen offen.';
    return 'Gerade nicht verfügbar.';
  }

  function trigger(act) {
    var c = caps();
    if (c[act] === false) { Sound.play('error'); toast('NICHT MÖGLICH', whyNot(act), 'warn', 4500); return; }
    var fn = ACTIONS[act];
    if (!fn) return;
    Sound.play('click');
    Promise.resolve(fn()).catch(function (e) { toast('FEHLER', e && e.message ? e.message : String(e), 'down'); });
  }

  async function manualTrade(side) {
    var s = snap(), tk = s.tick || {}, d = digits();
    var buy = side === 'BUY';
    var px = buy ? tk.ask : tk.bid;
    var vol = toNum(s.volume);
    var lotTxt = vol !== null ? fmt(vol, 2) + ' Lot' + (s.lot_mode === 'max' ? ' (Max. Margin)' : '') : 'automatische Lot-Größe';
    var ok = await confirmBox({
      title: buy ? 'MANUELLER KAUF' : 'MANUELLER VERKAUF',
      icon: buy ? '▲' : '▼', kind: buy ? 'buy' : 'sell danger', okCls: buy ? 'buy' : 'danger',
      html: '<p><b>' + (buy ? 'KAUFEN (Long)' : 'VERKAUFEN (Short)') + ' ' + esc(fmtSymbol(s.symbol)) + '?</b></p>' +
        '<table><tr><td>MENGE</td><td>' + esc(lotTxt) + '</td></tr>' +
        '<tr><td>' + (buy ? 'ASK' : 'BID') + ' CA.</td><td>' + esc(fmt(px, d)) + '</td></tr>' +
        '<tr><td>SCHUTZ</td><td>Stop-Loss &amp; Take-Profit setzt der Bot automatisch</td></tr></table>' +
        '<p class="dim">Der Trade wird sofort zum Marktpreis ausgeführt.</p>',
      okLabel: '<u>J</u>A, ' + (buy ? 'KAUFEN' : 'VERKAUFEN')
    });
    if (!ok) return;
    /* Bei bestehender Live-Verbindung meldet das Ereignis „POSITION ERÖFFNET“ (mit SL/TP) den Trade –
       die Server-Antwort nicht zusätzlich als zweite, fast gleiche Meldung anzeigen. */
    var viaEvent = !!S.connected;
    var r = await run('trade', '/api/trade', { side: side }, buy ? 'KAUF' : 'VERKAUF', viaEvent);
    if (r && !r.message && !viaEvent) toast(buy ? 'KAUF' : 'VERKAUF', 'Order gesendet.', 'up');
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
    toast('CSV-EXPORT', n ? 'Trade-Liste wird gespeichert – zu finden im Ordner „Downloads“.'
      : 'Noch keine abgeschlossenen Trades – die Datei enthält nur die Kopfzeile.', '', 5500);
  }

  async function toggleSound() {
    var on = !Sound.enabled;
    S.preview = null;
    Sound.enabled = on;
    S.settings.app = Object.assign({}, S.settings.app, { sounds: on });
    if (S.snap && S.snap.app) S.snap.app.sounds = on;
    applyPrefs();
    if (on) { Sound.unlock(); Sound.play('open'); }
    try {
      await post('/api/settings', { app: { sounds: on } });
      toast('TÖNE', on ? 'Retro-Töne sind an.' : 'Töne sind aus.', '', 3000);
    } catch (e) {
      toast('FEHLER', 'Konnte Einstellung nicht speichern: ' + e.message, 'down');
    }
  }

  async function doQuit() {
    var closeOnExit = toBool(obj(S.settings.env).CLOSE_ON_EXIT);
    var lidOn = obj(snap().app).lid_mode === true;
    var ok = await confirmBox({
      title: 'APP BEENDEN', icon: '■', kind: 'danger', okCls: 'danger', focusCancel: true,
      html: '<p><b>Gold Scalper wirklich beenden?</b></p><p class="dim">Der Bot wird gestoppt und handelt nicht mehr. ' +
        (closeOnExit ? 'Offene Positionen werden laut Einstellung geschlossen.'
          : 'Offene Positionen bleiben durch Stop-Loss und Take-Profit beim Broker geschützt.') +
        '<br>Neu starten: „Gold Scalper“ auf dem Schreibtisch doppelklicken.</p>' +
        (lidOn ? '<p class="warn">⚠ Achtung: Der <b>Deckel-Modus bleibt aktiv</b> – der Mac schläft beim Zuklappen ' +
          'NICHT ein (Hitze, Akku!). Vorher ausschalten: F2 → App &amp; Mac.</p>' : ''),
      okLabel: '<u>J</u>A, BEENDEN'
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
    Sound.play('click');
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

  /* ───────────────────────── Tastatur ───────────────────────── */
  var FKEYS = { 1: 'help', 2: 'setup', 3: 'csv', 4: 'sound', 5: 'start', 6: 'pause', 7: 'stop', 8: 'buy', 9: 'sell', 10: 'panic', 12: 'quit' };
  document.addEventListener('keydown', function (e) {
    if (document.body.classList.contains('booting')) { skipBoot(); }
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
    if (e.key === 'Escape' && menu && !menu.hidden) { closeMenu(); return; }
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
      name: 'help', cls: 'help-modal', title: 'HILFE · GOLD SCALPER', body: wrap,
      actions: [{ label: 'OK, VERSTANDEN', cls: 'primary', focus: true }]
    });
  }

  /* ───────────────────────── Setup (dynamisch aus SCHEMA) ───────────────────────── */
  function normSettings(s) {
    s = obj(s);
    if (!s.env && !s.app) return { env: clone(s) || {}, app: {}, flat: true };
    return { env: clone(obj(s.env)), app: clone(obj(s.app)) };
  }
  function fieldScope(f) { return f.scope === 'app' ? 'app' : 'env'; }
  function isPercent(f) {
    return !!(f.percent || f.as_percent || f.display === 'percent' || f.format === 'percent' ||
      (f.unit === '%' && (toNum(f.max) === null || toNum(f.max) <= 1)));
  }
  function isNullable(f) {
    return !!(f.nullable || f.allow_empty || f.allow_null || f.allow_none || f.optional || f.auto || f.auto_label || f.null_label ||
      (f.type === 'number' && f.default === null));
  }
  function optList(f) {
    return arr(f.options).map(function (o) {
      if (o && typeof o === 'object') return { value: String(o.value), label: o.label != null ? String(o.label) : String(o.value) };
      return { value: String(o), label: String(o) };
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
    if (f.type === 'number' && v === '' ) v = null;
    var nv = normVal(f, v);
    if (f.type === 'select' && nv === '' && optList(f).length) nv = normVal(f, f.default != null ? f.default : optList(f)[0].value);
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
      if (!arr(schema).length) { toast('SETUP', 'Keine Einstellungen verfügbar.', 'warn'); return; }
      buildSetup(arr(schema), settings);
    }
    getJSON('/api/settings').then(function (r) {
      if (r && arr(r.schema).length) S.schema = r.schema;
      if (r && r.settings) S.settings = normSettings(r.settings);
      go(S.schema, S.settings);
    }).catch(function () {
      if (S.schema.length) go(S.schema, S.settings);
      else toast('FEHLER', 'Einstellungen konnten nicht geladen werden.', 'down');
    });
  }

  function buildSetup(schema, settings) {
    var fields = schema.filter(function (f) { return f && f.key; }).map(function (f) {
      var n = Object.assign({}, f);
      n.type = ['bool', 'number', 'select', 'multi', 'text'].indexOf(f.type) >= 0 ? f.type : 'text';
      n.group = f.group || 'Allgemein';
      n.label = f.label || f.key;
      return n;
    });
    var groups = [], byGroup = {};
    fields.forEach(function (f) {
      if (!byGroup[f.group]) { byGroup[f.group] = []; groups.push(f.group); }
      byGroup[f.group].push(f);
    });
    var orig = {}, val = {}, ctl = {}, lastNum = {};
    fields.forEach(function (f) { orig[f.key] = readVal(f, settings); val[f.key] = clone(orig[f.key]); });

    var body = mk('div', 'setup-body');
    var nav = mk('nav', 'setup-nav');
    var list = mk('div', 'setup-fields');
    body.appendChild(nav);
    body.appendChild(list);
    var navBtns = [];
    var sections = [];
    groups.forEach(function (g, gi) {
      var b = mk('button', gi === 0 ? 'active' : '', esc(g.toUpperCase()));
      b.type = 'button';
      b.addEventListener('click', function () {
        sections[gi].scrollIntoView({ behavior: 'smooth', block: 'start' });
        setActive(gi);
        Sound.play('click');
      });
      nav.appendChild(b);
      navBtns.push(b);
      var sec = mk('section', 'sgroup');
      sec.appendChild(mk('h4', '', '═══ ' + esc(g.toUpperCase()) + ' ═══'));
      byGroup[g].forEach(function (f) { sec.appendChild(fieldRow(f)); });
      list.appendChild(sec);
      sections.push(sec);
    });
    nav.appendChild(mk('div', 'nav-hint', 'Änderungen an Theme, Röhren-Effekten und Tönen siehst du sofort.<br><br>* = geändert'));
    function setActive(i) { navBtns.forEach(function (b, j) { b.classList.toggle('active', i === j); }); }
    list.addEventListener('scroll', function () {
      var top = list.getBoundingClientRect().top + 30, idx = 0;
      sections.forEach(function (s, i) { if (s.getBoundingClientRect().top <= top) idx = i; });
      if (list.scrollTop + list.clientHeight >= list.scrollHeight - 4) idx = sections.length - 1;
      setActive(idx);
    });

    var msg = mk('div', 'setup-msg');
    var actions = mk('div', 'modal-actions');
    var left = mk('div', 'left', '⏎ Speichern mit Strg/⌘+Enter · ESC verwirft');
    var right = mk('div', 'right');
    var bCancel = mk('button', 'btn', 'ABBRECHEN');
    var bSave = mk('button', 'btn primary', 'SPEICHERN');
    bCancel.type = bSave.type = 'button';
    right.appendChild(bCancel);
    right.appendChild(bSave);
    actions.appendChild(left);
    actions.appendChild(right);
    var extra = mk('div');
    extra.appendChild(msg);
    extra.appendChild(actions);

    var modal = openModal({
      name: 'setup', cls: 'setup', title: 'SETUP · EINSTELLUNGEN', body: body, bodyCls: 'no-pad', extra: extra,
      closeOnBg: false,
      onCancel: function (m) { S.preview = null; applyPrefs(); m.close(false); },
      onKey: function (e) {
        if ((e.ctrlKey || e.metaKey) && (e.key === 'Enter' || e.key.toLowerCase() === 's')) { e.preventDefault(); save(); }
      }
    });
    bCancel.addEventListener('click', function () { Sound.play('click'); modal.cancel(); });
    bSave.addEventListener('click', function () { Sound.play('click'); save(); });
    refreshAll();
    var first = list.querySelector('button, input');
    if (first) setTimeout(function () { try { first.focus({ preventScroll: true }); } catch (e) { /* egal */ } }, 30);

    /* ---- Felder ---- */
    function fieldRow(f) {
      var row = mk('div', 'sfield');
      row.dataset.key = f.key;
      var lab = mk('div', 'sf-label', '<span class="sf-name">' + esc(f.label) + '</span><span class="sf-key">' + esc(f.key) + '</span>');
      var c = mk('div', 'sf-ctrl');
      row.appendChild(lab);
      row.appendChild(c);
      var help = f.help ? mk('div', 'sf-help', esc(f.help)) : null;
      var err = mk('div', 'sf-err');
      err.hidden = true;
      var item = { f: f, row: row, err: err, refresh: function () {} };
      ctl[f.key] = item;
      if (f.type === 'bool') buildBool(f, c, item);
      else if (f.type === 'number') buildNumber(f, c, item);
      else if (f.type === 'select') buildSelect(f, c, item);
      else if (f.type === 'multi') buildMulti(f, c, item);
      else buildText(f, c, item);
      if (help) row.appendChild(help);
      if (f.key === 'lid_mode') row.appendChild(lidWarning(f));
      else if (f.warning) row.appendChild(mk('div', 'sf-warn', '⚠ ' + esc(f.warning)));
      if (f.key === 'autostart_login') row.appendChild(mk('div', 'sf-help', 'Startet den Bot-Server unsichtbar bei jeder Anmeldung am Mac – die Oberfläche öffnest du dann über das Symbol auf dem Schreibtisch.'));
      row.appendChild(err);
      return row;
    }
    function lidWarning(f) {
      var a = obj(snap().app);
      var status = a.lid_mode === true ? '<b>AKTIV</b>' : a.lid_mode === false ? 'AUS' : 'unbekannt';
      var w = mk('div', 'sf-warn',
        '⚠ <b>ACHTUNG:</b> ' + (f.warning ? esc(f.warning) + ' ' : '') +
        'Beim Einschalten fragt macOS nach deinem <b>Admin-Passwort</b>. Zugeklappt nur mit ' +
        '<b>Netzteil</b> und auf einer harten, freien Unterlage betreiben – das MacBook kann warm werden. ' +
        'Nicht in Taschen oder unter Decken! Aktueller Status: ' + status +
        (a.is_macos === false ? '<br>Hinweis: Diese Funktion gibt es nur auf dem Mac.' : ''));
      return w;
    }
    function changed(key) {
      var item = ctl[key];
      item.row.classList.toggle('dirty', !same(val[key], orig[key]));
      var f = item.f;
      if (fieldScope(f) === 'app' && (key === 'theme' || key === 'crt_effects' || key === 'sounds')) {
        S.preview = Object.assign({}, S.preview || {});
        S.preview[key] = val[key];
        applyPrefs();
        if (key === 'sounds' && val[key]) { Sound.unlock(); Sound.play('open'); }
      }
      validateField(key);
      refreshDeps();
      updateNote();
    }
    function chkHTML(on, label) {
      return '<span class="box">' + (on ? '[■]' : '[ ]') + '</span><span class="state">' + esc(label) + '</span>';
    }
    function buildBool(f, c, item) {
      var b = mk('button', 'chk');
      b.type = 'button';
      b.setAttribute('role', 'switch');
      item.refresh = function () {
        var on = !!val[f.key];
        b.setAttribute('aria-checked', on ? 'true' : 'false');
        b.innerHTML = chkHTML(on, on ? 'AN' : 'AUS');
        b.disabled = !!item.disabled;
      };
      b.addEventListener('click', function () { val[f.key] = !val[f.key]; Sound.play('click'); item.refresh(); changed(f.key); });
      c.appendChild(b);
    }
    function buildSelect(f, c, item) {
      var opts = optList(f);
      if (opts.length > 6) {
        var sel = mk('select', 'inp text');
        opts.forEach(function (o) { var op = mk('option', '', esc(o.label)); op.value = o.value; sel.appendChild(op); });
        sel.addEventListener('change', function () { val[f.key] = sel.value; changed(f.key); });
        item.refresh = function () { sel.value = val[f.key]; sel.disabled = !!item.disabled; };
        c.appendChild(sel);
        return;
      }
      var wrap = mk('div', 'radio-list' + (opts.length <= 3 && opts.every(function (o) { return o.label.length < 16; }) ? ' inline' : ''));
      wrap.setAttribute('role', 'radiogroup');
      var btns = opts.map(function (o) {
        var b = mk('button', 'chk');
        b.type = 'button';
        b.setAttribute('role', 'radio');
        b.addEventListener('click', function () { val[f.key] = o.value; Sound.play('click'); item.refresh(); changed(f.key); });
        wrap.appendChild(b);
        return { b: b, o: o };
      });
      item.refresh = function () {
        btns.forEach(function (x) {
          var on = val[f.key] === x.o.value;
          x.b.setAttribute('aria-checked', on ? 'true' : 'false');
          x.b.innerHTML = '<span class="box">' + (on ? '(•)' : '( )') + '</span><span>' + esc(x.o.label) + '</span>';
          x.b.disabled = !!item.disabled;
        });
      };
      c.appendChild(wrap);
    }
    function buildMulti(f, c, item) {
      var opts = optList(f);
      var wrap = mk('div', 'radio-list');
      var btns = opts.map(function (o) {
        var b = mk('button', 'chk');
        b.type = 'button';
        b.setAttribute('role', 'checkbox');
        b.addEventListener('click', function () {
          var cur = arr(val[f.key]).slice();
          var i = cur.indexOf(o.value);
          if (i >= 0) cur.splice(i, 1); else cur.push(o.value);
          val[f.key] = opts.map(function (x) { return x.value; }).filter(function (v) { return cur.indexOf(v) >= 0; });
          Sound.play('click');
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
          x.b.innerHTML = '<span class="box">' + (on ? '[■]' : '[ ]') + '</span><span>' + esc(x.o.label) + '</span>';
          x.b.disabled = !!item.disabled;
        });
        hint.textContent = cur.length ? '' : '→ ' + (f.empty_label || 'Keine Auswahl = alle');
      };
      c.appendChild(wrap);
      c.appendChild(hint);
    }
    function buildText(f, c, item) {
      var inp = mk('input', 'inp text');
      inp.type = 'text';
      inp.spellcheck = false;
      inp.autocomplete = 'off';
      if (f.placeholder) inp.placeholder = f.placeholder;
      inp.addEventListener('input', function () { val[f.key] = inp.value; changed(f.key); });
      item.refresh = function () { if (inp.value !== val[f.key]) inp.value = val[f.key]; inp.disabled = !!item.disabled; };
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
      var minus = mk('button', 'step', '−'), plus = mk('button', 'step', '+');
      minus.type = plus.type = 'button';
      minus.title = 'weniger';
      plus.title = 'mehr';
      var inp = mk('input', 'inp');
      inp.type = 'text';
      inp.inputMode = 'decimal';
      inp.autocomplete = 'off';
      inp.spellcheck = false;
      var auto = null;
      if (nullable) {
        auto = mk('button', 'chk');
        auto.type = 'button';
        auto.setAttribute('role', 'checkbox');
        auto.title = 'Leer lassen = automatisch nach Sitzungsprofil';
        auto.addEventListener('click', function () {
          if (val[f.key] === null) {
            var d = lastNum[f.key];
            if (d == null) d = toNum(f.default);
            if (d == null) d = min != null && max != null ? Number(((min + max) / 2).toFixed(dec + 2)) : (min != null ? min : 0);
            val[f.key] = d;
          } else {
            lastNum[f.key] = val[f.key];
            val[f.key] = null;
          }
          Sound.play('click');
          item.refresh();
          changed(f.key);
        });
      }
      function show(v) { return v === null ? '' : nfPlain(dec).format(Number((v * mul).toFixed(dec + 2))); }
      function stepBy(dir) {
        var cur = val[f.key];
        if (cur === null) cur = toNum(f.default) !== null ? toNum(f.default) : (min !== null ? min : 0);
        var n = Number(((cur * mul) + dir * dispStep).toFixed(dec + 2)) / mul;
        if (min !== null) n = Math.max(min, n);
        if (max !== null) n = Math.min(max, n);
        val[f.key] = Number(n.toFixed(dec + (pct ? 2 : 0) + 2));
        Sound.play('click');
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
        inp.classList.toggle('bad', !!item.badInput);
        if (auto) { var on = val[f.key] === null; auto.setAttribute('aria-checked', on ? 'true' : 'false'); auto.innerHTML = chkHTML(on, 'AUTO'); }
        changed(f.key);
      });
      inp.addEventListener('blur', function () { if (!item.badInput) inp.value = show(val[f.key]); });
      inp.addEventListener('keydown', function (e) {
        if (e.key === 'ArrowUp') { e.preventDefault(); stepBy(1); }
        else if (e.key === 'ArrowDown') { e.preventDefault(); stepBy(-1); }
      });
      item.refresh = function () {
        var v = val[f.key];
        var isAuto = nullable && v === null;
        if (document.activeElement !== inp || isAuto) inp.value = show(v);
        inp.placeholder = isAuto ? String(f.null_label || f.auto_label || f.empty_label || 'AUTO').toUpperCase() : '';
        inp.disabled = !!item.disabled || isAuto;
        minus.disabled = plus.disabled = !!item.disabled || isAuto;
        if (auto) {
          auto.setAttribute('aria-checked', isAuto ? 'true' : 'false');
          auto.innerHTML = chkHTML(isAuto, 'AUTO');
          auto.disabled = !!item.disabled;
        }
      };
      c.appendChild(minus);
      c.appendChild(inp);
      c.appendChild(plus);
      if (unit) c.appendChild(mk('span', 'unit', esc(unit)));
      if (auto) c.appendChild(auto);
      var rng = [];
      if (min !== null && max !== null) rng.push(nfPlain(dec).format(min * mul) + ' – ' + nfPlain(dec).format(max * mul));
      else if (min !== null) rng.push('ab ' + nfPlain(dec).format(min * mul));
      else if (max !== null) rng.push('bis ' + nfPlain(dec).format(max * mul));
      if (rng.length) c.appendChild(mk('span', 'range-hint', '(' + esc(rng[0]) + ')'));
      item.validate = function () {
        if (item.disabled) return '';
        if (item.badInput) return 'Bitte eine gültige Zahl eingeben' + (nullable ? ' (oder AUTO wählen).' : '.');
        var v = val[f.key];
        if (v === null) return nullable ? '' : 'Bitte einen Wert eingeben.';
        if (min !== null && v < min - 1e-9) return 'Der Wert muss mindestens ' + nfPlain(dec).format(min * mul) + (unit ? ' ' + unit : '') + ' sein.';
        if (max !== null && v > max + 1e-9) return 'Der Wert darf höchstens ' + nfPlain(dec).format(max * mul) + (unit ? ' ' + unit : '') + ' sein.';
        return '';
      };
    }

    function validateField(key) {
      var item = ctl[key];
      var e = item.validate ? item.validate() : '';
      item.err.textContent = e ? '▲ ' + e : '';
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
    function refreshAll() {
      fields.forEach(function (f) { ctl[f.key].refresh(); });
      refreshDeps();
      fields.forEach(function (f) { validateField(f.key); });
      updateNote();
    }
    function envChanged() {
      return fields.some(function (f) { return fieldScope(f) === 'env' && !same(val[f.key], orig[f.key]); });
    }
    function updateNote(errText) {
      var html = '';
      if (errText) html += '<div class="err">✖ ' + esc(errText) + '</div>';
      var st = snap().status;
      if (envChanged() && (st === 'RUNNING' || st === 'PAUSED' || st === 'HALTED' || st === 'STARTING')) {
        html += '<div class="note">Hinweis: Beim Speichern startet der Bot mit den neuen Einstellungen neu. Offene Positionen bleiben durch SL/TP geschützt und werden übernommen.</div>';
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
      if (bad) {
        updateNote('Bitte die markierten Felder korrigieren.');
        bad.row.scrollIntoView({ behavior: 'smooth', block: 'center' });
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
        toast('SETUP', 'Keine Änderungen.', '', 2500);
        return;
      }
      if (patch.app && patch.app.lid_mode === true) {
        var ok = await confirmBox({
          title: 'DECKEL-MODUS', icon: '!', kind: 'warn',
          html: '<p><b>Weiterlaufen bei zugeklapptem Deckel einschalten?</b></p>' +
            '<p class="dim">macOS fragt gleich nach deinem Admin-Passwort. Bitte nur mit angeschlossenem Netzteil ' +
            'und auf einer harten, freien Fläche betreiben (Wärme!). Ausschalten jederzeit hier im Setup.</p>',
          okLabel: '<u>J</u>A, EINSCHALTEN'
        });
        if (!ok) return;
      }
      saving = true;
      bSave.disabled = true;
      bSave.textContent = 'SPEICHERE …';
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
        toast('GESPEICHERT', r.message || 'Einstellungen gespeichert.', 'up', 6000);
        Sound.play('open');
        render();
      } catch (e) {
        updateNote(e.message || 'Speichern fehlgeschlagen.');
        Sound.play('error');
        msg.scrollIntoView({ block: 'nearest' });
      } finally {
        saving = false;
        bSave.disabled = false;
        bSave.textContent = 'SPEICHERN';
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
    renderQuote();
    renderAccount();
    renderControls();
    renderSignals();
    renderStats();
    renderPositions();
    renderJournal();
    updateTitle();
    chartDirty = true;
  }

  function renderHeader() {
    var s = snap();
    setText('h-symbol', fmtSymbol(s.symbol));
    var st = s.status;
    var meta = !S.connected ? [S.quitting ? 'BEENDET' : 'OFFLINE', 'red', !S.quitting]
      : STATUS[st] || [st ? String(st).toUpperCase() : 'WARTE …', 'yellow', false];
    var led = $('h-led');
    var ledCls = 'led ' + meta[1] + (meta[2] ? ' blink' : '');
    if (led.className !== ledCls) led.className = ledCls;
    var hs = $('h-status');
    setText(hs, meta[0]);
    hs.className = 'st-' + meta[1];
    hs.title = s.status_text || '';

    var sess = s.session;
    var sh = '—';
    if (sess && (sess.label || sess.key)) {
      sh = esc(String(sess.label || sess.key).toUpperCase());
      if (sess.trade === false) sh += ' <span class="notrade">· KEIN HANDEL</span>';
    }
    setHTML('h-session', sh);
    var open = (sess && LAMPS[sess.key]) || [];
    ['clk-tokyo', 'clk-london', 'clk-ny'].forEach(function (id) { setCls(id, 'open', open.indexOf(id) >= 0); });

    var conn = $('h-conn');
    var stale = S.connected && S.lastState && Date.now() - S.lastState > 5000;
    setText(conn, !S.connected ? '○ OFFLINE' : stale ? '◌ VERZÖGERT' : '● ONLINE');
    conn.classList.toggle('on', S.connected && !stale);
    conn.classList.toggle('warn', !!stale);

    /* Deckel-Modus (systemweit kein Ruhezustand) immer sichtbar machen; sonst kleines „WACH“ (caffeinate) */
    var app = obj(s.app), lid = $('h-lid');
    if (lid) {
      var lidOn = S.connected && app.lid_mode === true;
      var awake = S.connected && !lidOn && app.keep_awake_active === true;
      lid.hidden = !(lidOn || awake);
      setCls('hdr', 'has-lid', !lid.hidden);
      setHTML(lid, '<span class="lid-ico">' + (lidOn ? '☾' : '☀') + '</span><span class="lid-txt"> ' +
        (lidOn ? 'DECKEL AN' : 'WACH') + '</span>');
      var lidCls = 'badge ' + (lidOn ? 'lid' : 'awake');
      if (lid.className !== lidCls) lid.className = lidCls;
      lid.title = lidOn ? 'Deckel-Modus AKTIV: Der Mac schläft auch zugeklappt nicht ein – auch nach dem Beenden ' +
        'der App. Nur mit Netzteil verwenden! Ausschalten: F2 → App & Mac.'
        : 'Mac bleibt wach, solange der Bot läuft (bei offenem Deckel).';
    }

    var acc = s.account;
    var mode = acc && acc.mode ? String(acc.mode).toUpperCase() : '';
    var badge = $('h-mode');
    setText(badge, mode || (S.connected ? 'KEIN KONTO' : '—'));
    badge.className = 'badge' + (mode === 'DEMO' ? ' demo' : mode === 'REAL' || mode === 'LIVE' ? ' real' : '');
  }

  var lastBid = null, lastAsk = null;
  function pxHTML(v, d) {
    if (!isNum(v)) return '<span class="q-pre q-none">----,</span><span class="q-big q-none">--</span>';
    var s = fmt(v, d);
    var pre, big, sup = '';
    if (d >= 2) {
      var i = s.lastIndexOf(',');
      pre = s.slice(0, i + 1);
      var dec = s.slice(i + 1);
      big = dec.slice(0, 2);
      sup = dec.slice(2);
    } else if (d === 1) {
      pre = s.slice(0, -1); big = s.slice(-1);
    } else {
      pre = s.slice(0, -2); big = s.slice(-2);
    }
    return '<span class="q-pre">' + esc(pre) + '</span><span class="q-big">' + esc(big) + '</span>' +
      (sup ? '<span class="q-pre">' + esc(sup) + '</span>' : '');
  }
  function tickDir(box, arrow, v, last) {
    if (!isNum(v) || !isNum(last) || v === last) return;
    var up = v > last;
    box.classList.toggle('dir-up', up);
    box.classList.toggle('dir-down', !up);
    setText(arrow, up ? '▲' : '▼');
    box.classList.remove('tick-up', 'tick-down');
    void box.offsetWidth;
    box.classList.add(up ? 'tick-up' : 'tick-down');
    clearTimeout(box._t);
    box._t = setTimeout(function () { box.classList.remove('tick-up', 'tick-down'); }, 260);
  }
  function renderQuote() {
    var s = snap(), tk = s.tick, d = digits(), mk2 = s.market;
    var bid = tk && isNum(tk.bid) ? tk.bid : null, ask = tk && isNum(tk.ask) ? tk.ask : null;
    setHTML('q-bid', pxHTML(bid, d));
    setHTML('q-ask', pxHTML(ask, d));
    tickDir($('q-bid-box'), 'q-bid-arrow', bid, lastBid);
    tickDir($('q-ask-box'), 'q-ask-arrow', ask, lastAsk);
    if (bid === null) { $('q-bid-box').classList.remove('dir-up', 'dir-down'); setText('q-bid-arrow', ''); }
    if (ask === null) { $('q-ask-box').classList.remove('dir-up', 'dir-down'); setText('q-ask-arrow', ''); }
    lastBid = bid;
    lastAsk = ask;
    var sp = tk ? toNum(tk.spread_pts) : null;
    if (sp === null && bid !== null && ask !== null) sp = (ask - bid) * Math.pow(10, d);
    var spEl = $('q-spread');
    setText(spEl, sp === null ? '--' : fmt(sp, 0));
    var spMean = mk2 ? toNum(mk2.spread_mean_pts) : null;
    var maxSp = toNum(obj(S.settings.env).MAX_SPREAD_POINTS);
    spEl.classList.toggle('wide', sp !== null && ((spMean !== null && sp > spMean * 1.6) || (maxSp !== null && sp > maxSp)));
    var mid = bid !== null && ask !== null ? (bid + ask) / 2 : null;
    setText('q-mid', fmt(mid, d));
    var pts = arr(S.hist.prices);
    var first = null;
    for (var i = 0; i < pts.length; i++) { if (Array.isArray(pts[i]) && isNum(pts[i][1])) { first = pts[i][1]; break; } }
    var chg = mid !== null && first !== null ? mid - first : null;
    setText('q-chg', fmtSigned(chg, d));
    signCls('q-chg', chg);
    var rg = mk2 && mk2.regime ? String(mk2.regime).toUpperCase() : '';
    setText('q-regime', rg ? (REGIMES[rg] || rg) : '—');
    setText('q-spmean', spMean !== null ? fmt(spMean, 0) + ' PTS' : '—');
    var hi = mk2 ? toNum(mk2.hi) : null, lo = mk2 ? toNum(mk2.lo) : null;
    var hl = $('q-hl');
    setText(hl, hi !== null && lo !== null ? fmt(hi - lo, d) : '—');
    hl.title = hi !== null && lo !== null ? 'Hoch ' + fmt(hi, d) + ' / Tief ' + fmt(lo, d) + ' (Breakout-Fenster)' : '';
    var age = tk ? toNum(tk.age_ms) : null;
    var ageEl = $('q-age');
    setText(ageEl, age === null ? '—' : age >= 10000 ? fmt(age / 1000, 0) + ' S' : fmt(age, 0) + ' MS');
    ageEl.classList.toggle('warn', age !== null && age > 3000);
    var st = obj(s.stats);
    setText('q-title-r', isNum(st.tick_rate) ? fmt(st.tick_rate, 1) + ' TICKS/S' : fmtSymbol(s.symbol));
    var se = s.session;
    setHTML('q-session', se && (se.label || se.key)
      ? esc(String(se.label || se.key).toUpperCase()) + (se.trade === false ? ' <span class="notrade">· PAUSE</span>' : ' <span class="up">✓</span>')
      : '—');
  }

  function bar(frac, cells, cls) {
    frac = clamp(frac, 0, 1);
    var exact = frac * cells, full = Math.floor(exact), rem = exact - full;
    var s = '█'.repeat(full);
    var part = '';
    if (full < cells && rem > 0.2) part = rem > 0.7 ? '▓' : rem > 0.45 ? '▒' : '░';
    var empty = cells - full - (part ? 1 : 0);
    return '<span class="' + (cls || '') + '">' + s + part + '</span><span class="e">' + '·'.repeat(Math.max(0, empty)) + '</span>';
  }
  function goalCells() { var w = window.innerWidth; return w >= 1400 ? 14 : w >= 1181 ? 11 : w >= 1100 ? 9 : 16; }
  function renderAccount() {
    var s = snap(), a = s.account || null, st = obj(s.stats), cur = currency();
    setText('a-equity', a ? fmt(a.equity, 2) : '—');
    var today = toNum(st.today);
    var tEl = $('a-today');
    setText(tEl, today === null ? '—' : fmtSigned(today, 2));
    signCls(tEl, today);
    setText('a-balance', a ? fmt(a.balance, 2) + (cur ? ' ' + cur : '') : '—');
    var fl = a ? toNum(a.profit) : null;
    setText('a-float', fl === null ? '—' : fmtSigned(fl, 2));
    signCls('a-float', fl);
    setText('a-margin', a ? fmt(a.margin_free, 2) : '—');
    var vol = toNum(s.volume);
    var lm = s.lot_mode === 'max' ? ' MAX' : s.lot_mode === 'fix' || s.lot_mode === 'fixed' ? ' FIX' : '';
    setText('a-lot', vol === null ? '—' : fmt(vol, 2) + lm);
    setText('c-lot', vol === null ? '—' : fmt(vol, 2));
    var tr = $('a-title-r');
    if (a && (a.login || a.server)) {
      setText(tr, (a.login ? '#' + a.login : '') + (isNum(a.leverage) ? ' · 1:' + a.leverage : '') + (cur ? ' · ' + cur : ''));
      tr.title = (a.server || '') + (a.login ? ' – Konto ' + a.login : '');
    } else setText(tr, cur || '—');

    var env = obj(S.settings.env);
    var target = toNum(env.DAILY_PROFIT_TARGET), limit = toNum(env.DAILY_LOSS_LIMIT);
    var g = $('a-goal');
    if (today !== null && today < 0 && limit !== null && limit > 0) {
      g.hidden = false;
      setText('a-goal-lbl', 'VERLUST-LIMIT');
      setHTML('a-goal-bar', bar(-today / limit, goalCells(), 'down'));
      setText('a-goal-val', fmt(-today, -today < 10 ? 2 : 0) + ' / ' + fmt(limit, limit % 1 ? 2 : 0));
    } else if (target !== null && target > 0) {
      g.hidden = false;
      setText('a-goal-lbl', 'TAGESZIEL');
      setHTML('a-goal-bar', bar((today || 0) / target, goalCells(), (today || 0) >= target ? 'up' : ''));
      var tg = Math.max(0, today || 0);
      setText('a-goal-val', fmt(tg, tg < 10 ? 2 : 0) + ' / ' + fmt(target, target % 1 ? 2 : 0));
    } else {
      g.hidden = true;
    }
  }

  function renderControls() {
    var s = snap(), c = caps();
    document.querySelectorAll('[data-act]').forEach(function (b) {
      if (b.closest('.menu') || b.closest('.modal')) return;
      var act = b.getAttribute('data-act');
      if (act in c) b.disabled = !c[act];
    });
    var p = isPaused();
    setText('k-pause-lbl', p ? 'WEITER' : 'PAUSE');
    setText('k-pause-ico', p ? '▶' : '❚❚');
    setText('fk-pause', p ? 'WEITER' : 'PAUSE');
    var kp = document.querySelector('.k-pause');
    if (kp) kp.classList.toggle('is-paused', p);

    var txt = s.status_text || (S.connected ? (S.snap ? '' : 'Lade Daten …') : 'Keine Verbindung zum Bot-Server …');
    if (!txt && s.status) txt = (STATUS[s.status] || [s.status])[0];
    setText('c-status-text', txt);
    $('c-status').title = txt;
    var al = $('c-alert');
    var alert = '';
    var warnOnly = false;
    if (s.error) alert = '✖ ' + s.error;
    else if (s.halted_reason) { alert = '■ ' + s.halted_reason; warnOnly = /tagesziel/i.test(s.halted_reason); }
    else if (s.session && s.session.trade === false && (s.status === 'RUNNING')) { alert = '◌ Sitzung ohne Handel – Bot wartet'; warnOnly = true; }
    al.hidden = !alert;
    setText(al, alert);
    al.title = alert;
    al.classList.toggle('warn', warnOnly);
    setText('c-mode', s.strategy ? (STRATS[s.strategy] || String(s.strategy).toUpperCase()) : '—');
    setText('c-backend', s.backend ? (BACKENDS[s.backend] || String(s.backend).toUpperCase()) : '—');
  }

  var GKEYS = ['bo_long', 'bo_short', 'mr_long', 'mr_short'];
  function gaugeHTML(v, min, cells) {
    var hasV = isNum(v);
    v = hasV ? clamp(v, 0, 1) : 0;
    var mIdx = isNum(min) ? clamp(Math.round(min * cells), 0, cells) : -1;
    var exact = v * cells, full = Math.floor(exact), rem = exact - full;
    var hot = hasV && isNum(min) && v >= min && v > 0;
    var out = '', run = '', runCls = null;
    function flush() { if (run) { out += runCls ? '<span class="' + runCls + '">' + run + '</span>' : run; run = ''; } }
    function push(ch, cls) { if (cls !== runCls) { flush(); runCls = cls; } run += ch; }
    for (var i = 0; i < cells; i++) {
      if (i === mIdx) { push('┃', 'm'); }
      if (!hasV) push('·', 'e');
      else if (i < full) push('█', hot ? 'f-hot' : null);
      else if (i === full && rem > 0.2) push(rem > 0.7 ? '▓' : rem > 0.45 ? '▒' : '░', hot ? 'f-hot' : null);
      else push('·', 'e');
    }
    if (mIdx === cells) push('┃', 'm');
    flush();
    return out;
  }
  function zbarHTML(v, range, half) {
    if (!isNum(v)) return '<span class="e">' + '·'.repeat(half) + '</span><span class="c">│</span><span class="e">' + '·'.repeat(half) + '</span>';
    var n = Math.round(clamp(Math.abs(v) / range, 0, 1) * half);
    var left = v < 0 ? '·'.repeat(half - n) + '<span class="n">' + '█'.repeat(n) + '</span>' : '·'.repeat(half);
    var right = v > 0 ? '<span class="p">' + '█'.repeat(n) + '</span>' + '·'.repeat(half - n) : '·'.repeat(half);
    return left + '<span class="c">│</span>' + right;
  }
  function renderSignals() {
    var s = snap(), sc = s.scores || null, m = s.market || null;
    var min = sc ? toNum(sc.min_score) : null;
    var narrow = window.innerWidth < 1281;
    var cells = narrow ? 17 : 20;
    GKEYS.forEach(function (k) {
      var v = sc ? toNum(sc[k]) : null;
      setHTML('g-' + k, gaugeHTML(v, min, cells));
      setText('g-' + k + '-v', v === null ? '—' : fmt(v, 2));
      var row = $('g-' + k).parentNode;
      row.classList.toggle('ready', v !== null && min !== null && v >= min && v > 0);
    });
    setText('s-title-r', min === null ? 'MIN —' : 'MIN ┃ ' + fmt(min, 2));
    var bl = '';
    if (!sc) bl = S.snap && S.snap.status === 'RUNNING' ? 'Sammle Marktdaten …' : 'Keine Signaldaten – Bot läuft nicht';
    else if (sc.blocked) bl = '<span class="warn">■ GESPERRT: ' + esc(sc.blocked) + '</span>';
    else bl = '✓ BEREIT – warte auf Signal über der Markierung';
    setHTML('g-blocked', bl.indexOf('<span') === 0 ? bl : esc(bl));
    var half = narrow ? 6 : 8;
    var z = [['z-mom', m && m.mom_z, 3], ['z-bb', m && m.bb_z, 3], ['z-flow', m && m.flow, 1], ['z-spread', m && m.spread_z, 3]];
    z.forEach(function (x) {
      var v = toNum(x[1]);
      setHTML(x[0], zbarHTML(v, x[2], half));
      var vEl = $(x[0] + '-v');
      setText(vEl, v === null ? '—' : fmtSigned(v, 2));
    });
    setText('s-atr', m && isNum(m.atr) ? fmt(m.atr, 2) : '—');
    var er = m ? toNum(m.er) : null;
    setText('s-er', er === null ? '—' : fmt(er, 2) + (er >= 0.45 ? ' ↗' : er <= 0.3 ? ' ↔' : ''));
  }

  function renderStats() {
    var s = snap(), st = s.stats || null;
    var cur = currency();
    function g(k) { return st ? toNum(st[k]) : null; }
    var trades = g('trades'), wins = g('wins'), losses = g('losses');
    setText('st-trades', trades === null ? '—' : fmt(trades, 0));
    setText('st-wl', wins === null && losses === null ? '—' : fmt(wins || 0, 0) + ' / ' + fmt(losses || 0, 0));
    var wr = null;
    if (trades && wins !== null) wr = wins / trades * 100;
    else if (g('winrate') !== null) wr = g('winrate') <= 1 && !(trades > 0) ? g('winrate') * 100 : g('winrate');
    setText('st-winrate', wr === null ? '—' : fmt(wr, 0) + ' %');
    var pf = g('profit_factor');
    setText('st-pf', pf !== null ? fmt(pf, 2) : (wins && !losses ? '∞' : '—'));
    var net = g('net');
    setText('st-net', net === null ? '—' : fmtSigned(net, 2) + (cur ? ' ' + cur : ''));
    signCls('st-net', net);
    setText('st-signals', g('signals') === null ? '—' : fmt(g('signals'), 0));
    setText('st-best', g('best') === null ? '—' : fmtSigned(g('best'), 2));
    signCls('st-best', g('best'));
    setText('st-worst', g('worst') === null ? '—' : fmtSigned(g('worst'), 2));
    signCls('st-worst', g('worst'));
    setText('st-ticks', g('ticks') === null ? '—' : fmt(g('ticks'), 0));
    setText('st-rate', g('tick_rate') === null ? '—' : fmt(g('tick_rate'), 1));
    function ms(v) { return v === null || v <= 0 ? '—' : fmt(v, v < 100 ? 1 : 0) + ' MS'; }
    setText('st-lat-last', ms(g('latency_last_ms')));
    setText('st-lat-avg', ms(g('latency_avg_ms')));
    setText('st-lat-min', ms(g('latency_min_ms')));
    var sk = st ? obj(st.skipped) : {};
    var keys = Object.keys(sk).filter(function (k) { return isNum(sk[k]) && sk[k] > 0; }).sort(function (a, b) { return sk[b] - sk[a]; });
    setHTML('st-skips', keys.length ? 'AUSGELASSEN: ' + keys.slice(0, 4).map(function (k) { return esc(k) + ' <b>' + fmt(sk[k], 0) + '</b>'; }).join(' · ') : '');
    $('st-skips').title = keys.map(function (k) { return k + ': ' + sk[k]; }).join('\n');
    var up = toNum(s.uptime_sec);
    setText('st-title-r', up === null ? '—' : 'LAUFZEIT ' + fmtUptime(up));
  }

  function renderPositions() {
    var s = snap(), d = digits(), ps = arr(s.positions).filter(Boolean);
    var html;
    if (!ps.length) {
      html = '<tr class="empty"><td colspan="10">— KEINE OFFENEN POSITIONEN —</td></tr>';
    } else {
      html = ps.map(function (p) {
        var side = String(p.side || '').toUpperCase();
        var buy = side === 'BUY';
        var pr = toNum(p.profit);
        function px(v) { v = toNum(v); return v === null || v === 0 ? '—' : fmt(v, d); }
        return '<tr>' +
          '<td class="c-opt dim">#' + esc(p.ticket != null ? p.ticket : '—') + '</td>' +
          '<td class="' + (buy ? 'side-buy' : 'side-sell') + '">' + (buy ? '▲ ' : side === 'SELL' ? '▼ ' : '') + esc(side || '—') + '</td>' +
          '<td class="r">' + esc(fmt(p.volume, 2)) + '</td>' +
          '<td class="r">' + esc(px(p.price_open)) + '</td>' +
          '<td class="r hi c-opt2">' + esc(px(p.price_current)) + '</td>' +
          '<td class="r down">' + esc(px(p.sl)) + '</td>' +
          '<td class="r up">' + esc(px(p.tp)) + '</td>' +
          '<td class="r pl ' + (pr > 0 ? 'up' : pr < 0 ? 'down' : '') + '">' + esc(fmtSigned(pr, 2)) + '</td>' +
          '<td class="c-opt2">' + esc(p.model || '—') + (p.bot === false ? '<span class="tag">EXTERN</span>' : '') + '</td>' +
          '<td class="r c-opt dim">' + esc(fmtDur(p.age_sec)) + '</td></tr>';
      }).join('');
    }
    setHTML('pos-body', html);
    var tot = ps.reduce(function (a, p) { var v = toNum(p.profit); return a + (v || 0); }, 0);
    setText('pos-title-r', ps.length ? ps.length + ' · ' + fmtSigned(tot, 2) + curSfx() : '0');
  }

  function renderJournal() {
    var s = snap(), cl = arr(s.closed).filter(Boolean), d = digits();
    var key = cl.length + '|' + cl.slice(0, 50).map(function (c) { return c.ticket + ':' + c.profit + ':' + c.closed; }).join(',');
    var body = $('j-body');
    if (body._key === key) return;
    body._key = key;
    var seen = S.seenClosed;
    var nowSeen = {};
    var html;
    if (!cl.length) {
      html = '<tr class="empty"><td colspan="6">— NOCH KEINE TRADES —</td></tr>';
    } else {
      html = cl.slice(0, 50).map(function (c) {
        var side = String(c.side || '').toUpperCase(), buy = side === 'BUY';
        var pr = toNum(c.profit);
        var id = String(c.ticket) + '|' + c.closed;
        nowSeen[id] = 1;
        var isNew = seen && !seen[id];
        var tip = '#' + (c.ticket != null ? c.ticket : '—') + ' · ' + fmt(c.volume, 2) + ' Lot · ' + fmt(c.entry, d) + ' → ' + fmt(c.exit, d) +
          '\nGeöffnet ' + fmtClock(c.opened, true) + ' · Geschlossen ' + fmtClock(c.closed, true) + ' · Dauer ' + fmtDur(c.duration_sec);
        return '<tr' + (isNew ? ' class="new"' : '') + ' title="' + esc(tip) + '">' +
          '<td class="dim">' + esc(fmtClock(c.closed, false)) + '</td>' +
          '<td class="' + (buy ? 'side-buy' : 'side-sell') + '">' + (buy ? '▲' : side === 'SELL' ? '▼' : '') + esc(side || '—') + '</td>' +
          '<td>' + esc(c.model || '—') + '</td>' +
          '<td class="dim">' + esc(c.reason || '—') + '</td>' +
          '<td class="r c-opt dim">' + esc(fmtDur(c.duration_sec)) + '</td>' +
          '<td class="r pl ' + (pr > 0 ? 'up' : pr < 0 ? 'down' : '') + '">' + esc(fmtSigned(pr, 2)) + '</td></tr>';
      }).join('');
    }
    S.seenClosed = nowSeen;
    setHTML(body, html);
    var wins = cl.filter(function (c) { return toNum(c.profit) > 0; }).length;
    setText('j-title-r', cl.length ? cl.length + ' · ' + wins + ' ✓' : '0');
  }

  var lastTitle = 0;
  function updateTitle() {
    var now = Date.now();
    if (now - lastTitle < 1000) return;
    lastTitle = now;
    var s = snap(), tk = s.tick;
    var st = STATUS[s.status] ? STATUS[s.status][0] : (S.connected ? '' : 'OFFLINE');
    var px = tk && isNum(tk.bid) ? fmt(tk.bid, digits()) + ' · ' : '';
    var t = px + (st ? st + ' – ' : '') + 'GOLD SCALPER';
    if (document.title !== t) document.title = t;
  }

  /* ───────────────────────── Log-Konsole ───────────────────────── */
  var logBox = $('log'), logCursor = $('log-cursor'), logFollow = true, LOG_MAX = 200;
  var LV = { DEBUG: 'DBG', INFO: 'INF', WARNING: 'WRN', WARN: 'WRN', ERROR: 'ERR', CRITICAL: 'CRT' };
  function logLine(rec) {
    rec = obj(rec);
    var lvl = String(rec.level || 'INFO').toUpperCase();
    var div = document.createElement('div');
    div.className = 'll lv-' + lvl.toLowerCase();
    var d = parseTime(rec.ts);
    var ts = d ? pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + ':' + pad2(d.getSeconds()) : (typeof rec.ts === 'string' ? rec.ts.slice(11, 19) : '--:--:--');
    var a = document.createElement('span'); a.className = 'ts'; a.textContent = ts;
    var b = document.createElement('span'); b.className = 'lv'; b.textContent = LV[lvl] || lvl.slice(0, 3);
    var c = document.createElement('span'); c.className = 'nm'; c.textContent = String(rec.name || '').split('.').pop();
    var e = document.createElement('span'); e.className = 'msg'; e.textContent = rec.msg == null ? '' : String(rec.msg);
    div.appendChild(a); div.appendChild(b); div.appendChild(c); div.appendChild(e);
    if (rec.ts) div.title = String(rec.ts);
    return div;
  }
  function addLogs(recs, replace) {
    if (replace) {
      while (logBox.firstChild && logBox.firstChild !== logCursor) logBox.removeChild(logBox.firstChild);
    }
    var frag = document.createDocumentFragment();
    recs.slice(-LOG_MAX).forEach(function (r) { frag.appendChild(logLine(r)); });
    logBox.insertBefore(frag, logCursor);
    var n = logBox.children.length - 1;
    while (n > LOG_MAX) { logBox.removeChild(logBox.firstChild); n--; }
    if (logFollow) logBox.scrollTop = logBox.scrollHeight;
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
    $('log-live').hidden = logFollow;
  });
  if (window.ResizeObserver) {
    new ResizeObserver(function () { if (logFollow) logBox.scrollTop = logBox.scrollHeight; }).observe(logBox);
  }
  $('log-live').addEventListener('click', function (e) {
    e.stopPropagation();
    logFollow = true;
    logBox.scrollTop = logBox.scrollHeight;
    this.hidden = true;
  });
  $('log-clear').addEventListener('click', function (e) {
    e.stopPropagation();
    addLogs([], true);
    Sound.play('click');
  });

  /* ───────────────────────── Chart (Canvas) ───────────────────────── */
  var chartDirty = true;
  var cvChart = $('chart'), cvEq = $('eqchart');
  function fitCanvas(cv) {
    var r = cv.getBoundingClientRect();
    var dpr = Math.min(window.devicePixelRatio || 1, 3);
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
  function tagBox(ctx, C, x, y, text, fill, ink, font) {
    ctx.font = font;
    var tw = ctx.measureText(text).width;
    var h = 17;
    ctx.fillStyle = fill;
    ctx.beginPath();
    ctx.moveTo(x - 6, y);
    ctx.lineTo(x, y - h / 2);
    ctx.lineTo(x + tw + 8, y - h / 2);
    ctx.lineTo(x + tw + 8, y + h / 2);
    ctx.lineTo(x, y + h / 2);
    ctx.closePath();
    ctx.fill();
    ctx.fillStyle = ink;
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'left';
    ctx.fillText(text, x + 3, y + 1);
  }
  function tri(ctx, x, y, up, size) {
    ctx.beginPath();
    if (up) { ctx.moveTo(x, y - size); ctx.lineTo(x - size, y + size * 0.8); ctx.lineTo(x + size, y + size * 0.8); }
    else { ctx.moveTo(x, y + size); ctx.lineTo(x - size, y - size * 0.8); ctx.lineTo(x + size, y - size * 0.8); }
    ctx.closePath();
    ctx.fill();
  }

  function drawChart() {
    if (!cvChart || cvChart.offsetParent === null) return;
    var g = fitCanvas(cvChart), ctx = g.ctx, w = g.w, h = g.h;
    if (w < 60 || h < 50) return;
    var C = getColors(), d = digits(), crt = document.body.classList.contains('crt');
    var F = function (px) { return px + 'px ' + C.font; };
    var padL = 6, padR = 88, padT = 10, padB = 22;
    var pw = w - padL - padR, ph = h - padT - padB;
    var s = snap(), tk = s.tick;
    var pts = validPts(S.hist.prices);
    var nowS = Date.now() / 1000;
    /* Nur echte Live-Kurse als „live“ zeichnen – sonst (gestoppt, Fehler, keine Verbindung) gedimmt mit Hinweis */
    var liveFeed = S.connected && !!(tk && isNum(tk.bid) && isNum(tk.ask)) &&
      ['RUNNING', 'PAUSED', 'HALTED'].indexOf(s.status) >= 0;
    var lastHistT = pts.length ? pts[pts.length - 1][0] : null;
    if (liveFeed) {
      var live = (tk.bid + tk.ask) / 2;
      var lastT = pts.length ? pts[pts.length - 1][0] : nowS;
      var t = Math.abs(nowS - lastT) < 30 ? Math.max(nowS, lastT) : lastT + 0.5;
      pts = pts.concat([[t, live]]);
    }
    var tEnd = pts.length ? pts[pts.length - 1][0] : nowS;
    pts = pts.filter(function (p) { return p[0] >= tEnd - 901; });
    /* Zeitfenster: max. 15 min; solange erst wenig Historie da ist (frisch gestartet), wächst es
       ab 3 min mit – sonst klebte die Kurve als schmaler Strich am rechten Rand. */
    var win = 900;
    if (pts.length) win = clamp(Math.ceil((tEnd - pts[0][0]) / 60) * 60, 180, 900);
    var t0 = tEnd - win;
    var winMin = Math.round(win / 60);
    setText('ch-title', 'CHART · MID · ' + winMin + ' MIN');

    function X(t) { return padL + (t - t0) / win * pw; }
    // Rahmen der Plotfläche
    ctx.strokeStyle = rgba(C.fgRgb, 0.18);
    ctx.lineWidth = 1;
    ctx.strokeRect(padL + 0.5, padT + 0.5, pw, ph);

    if (pts.length < 2) {
      ctx.font = F(26);
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillStyle = (Math.floor(Date.now() / 600) % 2) ? C.fgDim : C.fg;
      ctx.fillText(S.connected ? 'WARTE AUF KURSDATEN …' : 'KEINE VERBINDUNG', padL + pw / 2, padT + ph / 2 - 8);
      ctx.font = F(18);
      ctx.fillStyle = C.fgDim;
      ctx.fillText(S.snap && S.snap.status === 'STOPPED' ? 'Bot starten mit F5 (oder ⌥5)' : '', padL + pw / 2, padT + ph / 2 + 18);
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
    var padY = (hi - lo) * 0.07;
    hi += padY; lo -= padY;
    function Y(v) { return padT + (hi - v) / (hi - lo) * ph; }

    // Gitter horizontal
    var step = niceStep((hi - lo) / 6);
    var sd = clamp(-Math.floor(Math.log10(step) + 1e-9), 0, d);
    if (step * Math.pow(10, sd) % 1 > 1e-6 && sd < d) sd++;
    ctx.font = F(17);
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'left';
    ctx.setLineDash([2, 4]);
    /* Achsenbeschriftung erst nach den Preisschildern zeichnen (verdeckte Werte auslassen) */
    var axisLabels = [];
    for (var v = Math.ceil(lo / step) * step; v <= hi; v += step) {
      var y = Math.round(Y(v)) + 0.5;
      ctx.strokeStyle = rgba(C.fgRgb, 0.13);
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + pw, y); ctx.stroke();
      axisLabels.push({ y: y, text: fmt(v, sd) });
    }
    // Gitter vertikal (Minuten)
    ctx.textAlign = 'center';
    ctx.textBaseline = 'alphabetic';
    for (var tm = Math.ceil(t0 / 60) * 60; tm <= tEnd; tm += 60) {
      var x = Math.round(X(tm)) + 0.5;
      var major = winMin <= 6 || Math.round(tm / 60) % 3 === 0;
      ctx.strokeStyle = rgba(C.fgRgb, major ? 0.12 : 0.05);
      ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, padT + ph); ctx.stroke();
      if (major && x > padL + 20 && x < padL + pw - 20) {
        var dt = new Date(tm * 1000);
        ctx.fillStyle = C.fgDim;
        ctx.fillText(pad2(dt.getHours()) + ':' + pad2(dt.getMinutes()), x, h - 5);
      }
    }
    ctx.setLineDash([]);

    // Hoch/Tief des Breakout-Fensters
    var tags = [];
    if (mhi !== null && mhi <= hi && mhi >= lo) hlLine(mhi, 'HOCH');
    if (mlo !== null && mlo <= hi && mlo >= lo) hlLine(mlo, 'TIEF');
    function hlLine(v, label) {
      var y = Math.round(Y(v)) + 0.5;
      ctx.strokeStyle = rgba(C.warnRgb, 0.55);
      ctx.setLineDash([6, 5]);
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + pw, y); ctx.stroke();
      ctx.setLineDash([]);
      ctx.font = F(15);
      ctx.fillStyle = rgba(C.warnRgb, 0.8);
      ctx.textAlign = 'left';
      ctx.textBaseline = label === 'HOCH' ? 'bottom' : 'top';
      ctx.fillText(label + ' ' + fmt(v, d), padL + 6, label === 'HOCH' ? y - 2 : y + 3);
    }

    // Fläche unter der Kurve
    var grad = ctx.createLinearGradient(0, padT, 0, padT + ph);
    grad.addColorStop(0, rgba(C.fgRgb, 0.20));
    grad.addColorStop(1, rgba(C.fgRgb, 0.0));
    ctx.beginPath();
    pts.forEach(function (p, i) { var px = X(p[0]), py = Y(p[1]); if (i) ctx.lineTo(px, py); else ctx.moveTo(px, py); });
    ctx.lineTo(X(pts[pts.length - 1][0]), padT + ph);
    ctx.lineTo(X(pts[0][0]), padT + ph);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();
    // Kurslinie mit Phosphor-Glühen
    ctx.beginPath();
    pts.forEach(function (p, i) { var px = X(p[0]), py = Y(p[1]); if (i) ctx.lineTo(px, py); else ctx.moveTo(px, py); });
    ctx.lineJoin = 'round';
    ctx.strokeStyle = C.fg;
    ctx.lineWidth = 1.7;
    if (crt) { ctx.shadowColor = rgba(C.fgRgb, 0.9); ctx.shadowBlur = 9; }
    ctx.stroke();
    ctx.shadowBlur = 0;

    // Offene Positionen: Einstieg / SL / TP
    var tagFont = F(16);
    poss.forEach(function (p) {
      var buy = String(p.side || '').toUpperCase() === 'BUY';
      var lines = [
        [toNum(p.price_open), C.fgHi, C.ink, [], (buy ? '▲ ' : '▼ ') + fmt(p.price_open, d)],
        [toNum(p.sl), C.down, '#fff', [7, 5], 'SL ' + fmt(p.sl, d)],
        [toNum(p.tp), C.up, C.ink, [7, 5], 'TP ' + fmt(p.tp, d)]
      ];
      lines.forEach(function (L) {
        if (L[0] === null || L[0] <= 0) return;
        var y = Math.round(Y(L[0])) + 0.5;
        ctx.strokeStyle = L[1];
        ctx.globalAlpha = 0.85;
        ctx.lineWidth = 1.2;
        ctx.setLineDash(L[3]);
        ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + pw, y); ctx.stroke();
        ctx.setLineDash([]);
        ctx.globalAlpha = 1;
        tags.push({ y: y, text: L[4], fill: L[1], ink: L[2] });
      });
    });

    // Trade-Marker (über den Positionslinien)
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
        var col = pr > 0 ? C.up : pr < 0 ? C.down : C.fgHi;
        ctx.fillStyle = col;
        ctx.save(); ctx.translate(mx, my); ctx.rotate(Math.PI / 4); ctx.fillRect(-4.5, -4.5, 9, 9); ctx.restore();
        ctx.strokeStyle = C.bg; ctx.lineWidth = 1;
        if (pr !== null) {
          var plTxt = fmtSigned(pr, 2);
          ctx.font = F(15);
          ctx.textAlign = 'center';
          ctx.textBaseline = 'bottom';
          /* dunkles Schild hinter dem Ergebnis, damit es über Kurslinie/Positionslinien lesbar bleibt */
          var plW = ctx.measureText(plTxt).width + 6;
          ctx.globalAlpha = 0.8;
          ctx.fillStyle = C.bg || '#000';
          ctx.fillRect(mx - plW / 2, my - 23, plW, 15);
          ctx.globalAlpha = 1;
          ctx.fillStyle = col;
          ctx.fillText(plTxt, mx, my - 8);
        }
      } else {
        ctx.fillStyle = buy ? C.up : C.down;
        if (crt) { ctx.shadowColor = buy ? C.up : C.down; ctx.shadowBlur = 8; }
        tri(ctx, mx, buy ? my + 11 : my - 11, buy, 7);
        ctx.shadowBlur = 0;
      }
    });

    // Letzter Kurs
    var last = pts[pts.length - 1];
    var lx = X(last[0]), ly = Y(last[1]);
    ctx.strokeStyle = rgba(C.fgRgb, 0.45);
    ctx.setLineDash([1, 3]);
    ctx.beginPath(); ctx.moveTo(lx, ly); ctx.lineTo(padL + pw, ly); ctx.stroke();
    ctx.setLineDash([]);
    var pulse = liveFeed ? 2.5 + 1.5 * Math.abs(Math.sin(Date.now() / 300)) : 2.5;
    ctx.fillStyle = liveFeed ? C.fgHi : C.fgDim;
    if (crt && liveFeed) { ctx.shadowColor = C.fg; ctx.shadowBlur = 12; }
    ctx.beginPath(); ctx.arc(lx, ly, pulse, 0, Math.PI * 2); ctx.fill();
    ctx.shadowBlur = 0;
    tags.push({ y: ly, text: fmt(last[1], d), fill: C.fg, ink: C.ink, main: true });

    // Preisschilder rechts (Überlappung vermeiden)
    tags.sort(function (a, b) { return a.y - b.y; });
    for (var i = 1; i < tags.length; i++) if (tags[i].y - tags[i - 1].y < 18) tags[i].y = tags[i - 1].y + 18;
    for (var j = tags.length - 1; j >= 0; j--) {
      if (tags[j].y > padT + ph) tags[j].y = padT + ph;
      if (j < tags.length - 1 && tags[j + 1].y - tags[j].y < 18) tags[j].y = tags[j + 1].y - 18;
    }
    ctx.font = F(17);
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'left';
    ctx.fillStyle = C.fgDim;
    axisLabels.forEach(function (al) {
      for (var k = 0; k < tags.length; k++) if (Math.abs(tags[k].y - al.y) < 16) return;
      ctx.fillText(al.text, padL + pw + 8, al.y + 1);
    });
    tags.forEach(function (tg) { tagBox(ctx, C, padL + pw + 7, tg.y, tg.text, tg.fill, tg.ink, tagFont); });

    // Spanne der Daten oben links
    ctx.font = F(16);
    ctx.textAlign = 'right';
    ctx.textBaseline = 'top';
    ctx.fillStyle = C.fgDim;
    var first = pts[0][1];
    setText('ch-title-r', 'H ' + fmt(dataHi, d) + ' · T ' + fmt(dataLo, d) + ' · Δ ' + fmtSigned(last[1] - first, d));

    if (!liveFeed) {
      // Alte Kurse nicht als live ausgeben: Plotfläche abdunkeln + Hinweis mit Datenstand
      ctx.save();
      ctx.globalAlpha = 0.62;
      ctx.fillStyle = C.bg;
      ctx.fillRect(padL + 1, padT + 1, pw - 2, ph - 2);
      ctx.restore();
      var st = s.status;
      var why = !S.connected ? 'keine Verbindung zum Bot' : st === 'STOPPED' ? 'Bot gestoppt – F5 = Start'
        : st === 'ERROR' ? 'Verbindungsfehler – siehe Log' : st === 'STARTING' ? 'Bot startet …' : 'keine aktuellen Kurse';
      var stand = '';
      if (lastHistT) { var ld = new Date(lastHistT * 1000); stand = ' · STAND ' + pad2(ld.getHours()) + ':' + pad2(ld.getMinutes()); }
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.font = F(26);
      ctx.fillStyle = C.warn;
      ctx.fillText('KEINE LIVE-KURSE' + stand, padL + pw / 2, padT + ph / 2 - 10);
      ctx.font = F(18);
      ctx.fillStyle = C.fgDim;
      ctx.fillText(why, padL + pw / 2, padT + ph / 2 + 16);
    }
  }

  function drawEquity() {
    if (!cvEq || cvEq.offsetParent === null) return;
    var g = fitCanvas(cvEq), ctx = g.ctx, w = g.w, h = g.h;
    if (w < 60 || h < 20) return;
    var C = getColors(), crt = document.body.classList.contains('crt');
    var F = function (px) { return px + 'px ' + C.font; };
    var pts = validPts(S.hist.equity);
    var padL = 6, padR = 88, padT = 16, padB = 4;
    var pw = w - padL - padR, ph = h - padT - padB;
    ctx.font = F(16);
    ctx.textBaseline = 'top';
    ctx.textAlign = 'left';
    ctx.fillStyle = C.fgDim;
    ctx.fillText('EQUITY-KURVE', padL + 2, 1);
    if (pts.length < 2) {
      ctx.textAlign = 'center';
      ctx.fillText('noch keine Daten', padL + pw / 2, padT + ph / 2 - 8);
      return;
    }
    // auf Pixelbreite verdichten
    var step = Math.max(1, Math.floor(pts.length / Math.max(50, pw)));
    var dp = [];
    for (var i = 0; i < pts.length; i += step) dp.push(pts[i]);
    if (dp[dp.length - 1] !== pts[pts.length - 1]) dp.push(pts[pts.length - 1]);
    var t0 = dp[0][0], t1 = dp[dp.length - 1][0];
    var lo = Infinity, hi = -Infinity;
    dp.forEach(function (p) { lo = Math.min(lo, p[1]); hi = Math.max(hi, p[1]); });
    if (hi - lo < 1) { var c = (hi + lo) / 2; hi = c + 0.5; lo = c - 0.5; }
    function X(t) { return padL + (t1 === t0 ? pw : (t - t0) / (t1 - t0) * pw); }
    function Y(v) { return padT + (hi - v) / (hi - lo) * ph; }
    var up = dp[dp.length - 1][1] >= dp[0][1];
    var rgb = up ? C.upRgb : C.downRgb;
    var grad = ctx.createLinearGradient(0, padT, 0, padT + ph);
    grad.addColorStop(0, rgba(rgb, 0.22));
    grad.addColorStop(1, rgba(rgb, 0));
    ctx.beginPath();
    dp.forEach(function (p, i) { if (i) ctx.lineTo(X(p[0]), Y(p[1])); else ctx.moveTo(X(p[0]), Y(p[1])); });
    ctx.lineTo(X(t1), padT + ph); ctx.lineTo(X(t0), padT + ph); ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();
    ctx.beginPath();
    dp.forEach(function (p, i) { if (i) ctx.lineTo(X(p[0]), Y(p[1])); else ctx.moveTo(X(p[0]), Y(p[1])); });
    ctx.strokeStyle = rgba(rgb, 0.95);
    ctx.lineWidth = 1.4;
    if (crt) { ctx.shadowColor = rgba(rgb, 0.8); ctx.shadowBlur = 6; }
    ctx.stroke();
    ctx.shadowBlur = 0;
    var lastV = dp[dp.length - 1][1];
    tagBox(ctx, C, padL + pw + 7, clamp(Y(lastV), padT + 8, padT + ph - 8), fmt(lastV, 2), up ? C.up : C.down, up ? C.ink : '#fff', F(16));
    ctx.font = F(14);
    ctx.textAlign = 'right';
    ctx.fillStyle = C.fgDim;
    ctx.textBaseline = 'top';
    var span = t1 - t0;
    var spanTxt = span >= 86400 ? fmt(span / 86400, 1) + ' TAGE' : span >= 3600 ? fmt(span / 3600, 1) + ' STD' : fmt(span / 60, 0) + ' MIN';
    ctx.fillText('MAX ' + fmt(hi, 2) + ' · MIN ' + fmt(lo, 2) + ' · ' + spanTxt, padL + pw - 2, 1);
  }

  function chartLoop() {
    if (!document.hidden && (chartDirty || (S.snap && S.snap.tick))) {
      chartDirty = false;
      try { drawChart(); drawEquity(); } catch (e) { /* Zeichnen darf nie die App stoppen */ if (window.console) console.warn(e); }
    }
  }
  setInterval(chartLoop, 250);
  if (window.ResizeObserver) {
    var ro = new ResizeObserver(function () { chartDirty = true; requestAnimationFrame(chartLoop); });
    ro.observe($('chart-wrap'));
    ro.observe($('eq-wrap'));
  }
  window.addEventListener('resize', function () { chartDirty = true; requestRender(); });
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(function () { colors = null; chartDirty = true; });

  /* ───────────────────────── Uhren ───────────────────────── */
  var clockFmt = {};
  function updateClocks() {
    var now = new Date();
    document.querySelectorAll('.clock').forEach(function (c) {
      var tz = c.getAttribute('data-tz');
      var f = clockFmt[tz];
      if (!f) {
        try { f = clockFmt[tz] = new Intl.DateTimeFormat('de-DE', { timeZone: tz, hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }); }
        catch (e) { f = clockFmt[tz] = new Intl.DateTimeFormat('de-DE', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }); }
      }
      setText(c.querySelector('.time'), f.format(now));
    });
    renderHeader();
  }
  setInterval(updateClocks, 1000);
  updateClocks();

  /* ───────────────────────── Laufband ───────────────────────── */
  var TAPE = [
    function () {
      var s = snap(), tk = s.tick;
      if (!tk || !isNum(tk.bid)) return [fmtSymbol(s.symbol), 'KEINE KURSE', ''];
      var mid = isNum(tk.ask) ? (tk.bid + tk.ask) / 2 : tk.bid;
      var pts = validPts(S.hist.prices), chg = pts.length ? mid - pts[0][1] : null;
      return [fmtSymbol(s.symbol), fmt(tk.bid, digits()) + ' / ' + fmt(tk.ask, digits()) + (chg !== null ? '  ' + (chg >= 0 ? '▲ ' : '▼ ') + fmtSigned(chg, digits()) : ''), chg > 0 ? 'up' : chg < 0 ? 'down' : ''];
    },
    function () { var tk = snap().tick; return tk && isNum(tk.spread_pts) ? ['SPREAD', fmt(tk.spread_pts, 0) + ' PTS', ''] : null; },
    function () { var a = snap().account; return a ? ['EQUITY', fmt(a.equity, 2) + curSfx(), ''] : null; },
    function () { var t = toNum(obj(snap().stats).today); return t === null ? null : ['HEUTE', fmtSigned(t, 2) + curSfx(), t > 0 ? 'up' : t < 0 ? 'down' : '']; },
    function () {
      var st = obj(snap().stats);
      if (!isNum(st.trades)) return null;
      var wr = st.trades ? (toNum(st.wins) || 0) / st.trades * 100 : 0;
      return ['TRADES', fmt(st.trades, 0) + '  WIN-RATE ' + fmt(wr, 0) + ' %', ''];
    },
    function () { var st = obj(snap().stats); return isNum(st.net) ? ['NETTO', fmtSigned(st.net, 2) + curSfx(), st.net > 0 ? 'up' : st.net < 0 ? 'down' : ''] : null; },
    function () { var se = snap().session; return se && se.label ? ['SITZUNG', String(se.label).toUpperCase() + (se.trade === false ? ' (KEIN HANDEL)' : ''), ''] : null; },
    function () { var m = snap().market; return m && m.regime ? ['REGIME', REGIMES[String(m.regime).toUpperCase()] || String(m.regime), ''] : null; },
    function () { var m = snap().market; return m && isNum(m.atr) ? ['ATR', fmt(m.atr, 2), ''] : null; },
    function () { var st = obj(snap().stats); return isNum(st.latency_avg_ms) && st.latency_avg_ms > 0 ? ['LATENZ Ø', fmt(st.latency_avg_ms, 1) + ' MS', ''] : null; },
    function () {
      var c = arr(snap().closed)[0];
      if (!c) return null;
      var pr = toNum(c.profit);
      return ['LETZTER TRADE', String(c.side || '') + ' ' + (c.model || '') + ' ' + fmtSigned(pr, 2) + ' (' + (c.reason || '—') + ')', pr > 0 ? 'up' : pr < 0 ? 'down' : ''];
    },
    function () { var p = botPositions(); return p.length ? ['OFFEN', p.length + ' POS. · ' + fmtSigned(p.reduce(function (a, x) { return a + (toNum(x.profit) || 0); }, 0), 2) + curSfx(), ''] : null; },
    function () {
      var s = snap();
      return ['STATUS', STATUS[s.status] ? STATUS[s.status][0] : (S.connected ? '—' : 'OFFLINE'), s.status === 'RUNNING' ? 'up' : s.status === 'ERROR' || s.status === 'HALTED' ? 'down' : ''];
    }
  ];
  var tapeWin = $('tape-win'), tapeTrack = $('tape-track'), tapeIdx = 0, tapeOff = 0, tapeLast = 0, tapeHover = false;
  function tapeHTML(v) {
    return '<span class="k">' + esc(v[0]) + '</span><span class="v ' + (v[2] || '') + '">' + esc(v[1]) + '</span><span class="sep">◆</span>';
  }
  function tapeItem() {
    for (var n = 0; n < TAPE.length; n++) {
      var gi = tapeIdx++ % TAPE.length;
      var v = null;
      try { v = TAPE[gi](); } catch (e) { v = null; }
      if (v) {
        var html = tapeHTML(v);
        var el = mk('span', 'tape-item', html);
        el._gen = gi;
        el._key = v[0];
        el._html = html;
        return el;
      }
    }
    return mk('span', 'tape-item', '<span class="k">GOLD SCALPER</span><span class="sep">◆</span>');
  }
  /* Bereits laufende Einträge aktuell halten – sonst stünde z. B. noch „STATUS GESTOPPT“
     oder „KEINE KURSE“ im Laufband, obwohl der Bot längst läuft. */
  function tapeRefresh() {
    var kids = tapeTrack.children;
    for (var i = 0; i < kids.length; i++) {
      var el = kids[i];
      if (el._gen == null) continue;
      var v = null;
      try { v = TAPE[el._gen](); } catch (e) { v = null; }
      if (!v) v = [el._key, '—', ''];
      var html = tapeHTML(v);
      if (el._html === html) continue;
      var w0 = i === 0 ? el.offsetWidth : 0;
      el.innerHTML = html;
      el._html = html;
      if (i === 0) tapeOff -= el.offsetWidth - w0;   /* linken Rand ruhig halten */
    }
  }
  setInterval(tapeRefresh, 1000);
  function tapeReset() {
    tapeTrack.innerHTML = '';
    tapeOff = tapeWin.clientWidth * 0.35;
    tapeIdx = 0;
  }
  function tapeFill() {
    var need = tapeWin.clientWidth + 300, guard = 0;
    while (tapeTrack.scrollWidth + tapeOff < need && guard++ < 40) tapeTrack.appendChild(tapeItem());
  }
  function tapeFrame(ts) {
    var dt = tapeLast ? Math.min(0.1, (ts - tapeLast) / 1000) : 0;
    tapeLast = ts;
    if (!tapeHover) tapeOff -= 62 * dt;
    var first = tapeTrack.firstChild;
    if (first) {
      var fw = first.offsetWidth;
      if (-tapeOff > fw) { tapeTrack.removeChild(first); tapeOff += fw; }
    }
    tapeFill();
    tapeTrack.style.transform = 'translate3d(' + tapeOff.toFixed(1) + 'px,0,0)';
    requestAnimationFrame(tapeFrame);
  }
  $('tape').addEventListener('mouseenter', function () { tapeHover = true; });
  $('tape').addEventListener('mouseleave', function () { tapeHover = false; });
  requestAnimationFrame(tapeFrame);

  /* ───────────────────────── Overlay (Verbindung / Beenden) ───────────────────────── */
  var spinTimer = null, spinPos = 0, nextTry = 0, attempt = 0;
  function showOverlay(mode) {
    var ov = $('overlay');
    if (!mode) {
      ov.hidden = true;
      clearInterval(spinTimer);
      spinTimer = null;
      return;
    }
    ov.hidden = false;
    ov.classList.toggle('quit', mode === 'quit');
    if (mode === 'quit') {
      setText('ov-title', 'APP BEENDET');
      setText('ov-info', 'Der Bot ist gestoppt. Du kannst dieses Fenster jetzt schließen.');
      $('ov-hint').innerHTML = 'Neu starten: „Gold Scalper“ auf dem Schreibtisch doppelklicken.<br>Offene Positionen bleiben durch Stop-Loss und Take-Profit beim Broker geschützt.';
      setText('ov-spin', '[ ■ ■ ■  AUF WIEDERSEHEN  ■ ■ ■ ]');
      clearInterval(spinTimer);
      spinTimer = null;
      return;
    }
    setText('ov-title', S.everConnected ? 'VERBINDUNG ZUM BOT VERLOREN – VERBINDE NEU …' : 'VERBINDE MIT DEM BOT …');
    if (!spinTimer) spinTimer = setInterval(spin, 120);
    spin();
  }
  function spin() {
    var W = 24, pos = spinPos++ % ((W - 4) * 2);
    var p = pos < W - 4 ? pos : (W - 4) * 2 - pos;
    var s = '';
    for (var i = 0; i < W; i++) {
      var dd = i - p;
      s += dd === 0 || dd === 3 ? '▒' : dd === 1 || dd === 2 ? '█' : dd === -1 || dd === 4 ? '░' : ' ';
    }
    setText('ov-spin', '[' + s + ']');
    var secs = Math.max(0, Math.ceil((nextTry - Date.now()) / 1000));
    setText('ov-info', attempt ? 'VERSUCH ' + attempt + (secs ? ' · NÄCHSTER IN ' + secs + ' S' : ' · VERBINDE …') : 'VERBINDE …');
  }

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
    if (!bootActive) showOverlay('lost');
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
  setInterval(function () { if (S.connected) renderHeader(); }, 2000);

  function handle(msg) {
    var type = msg && msg.type, data = msg ? msg.data : null;
    if (type === 'hello') {
      data = obj(data);
      var first = !S.everConnected;
      S.connected = true;
      S.everConnected = true;
      attempt = 0;
      S.snap = data.snapshot && typeof data.snapshot === 'object' ? data.snapshot : null;
      S.lastState = Date.now();
      var h = obj(data.history);
      S.hist = { prices: arr(h.prices), equity: arr(h.equity), markers: arr(h.markers) };
      if (arr(data.schema).length) S.schema = data.schema;
      if (data.settings) S.settings = normSettings(data.settings);
      addLogs(arr(data.logs), true);
      S.seenClosed = null;
      tapeReset();
      showOverlay(null);
      bootConnected();
      render();
      if (!first) toast('VERBUNDEN', 'Verbindung zum Bot wiederhergestellt.', 'up', 3500);
      return;
    }
    if (!S.connected) { S.connected = true; S.everConnected = true; attempt = 0; showOverlay(null); bootConnected(); }
    if (type === 'state') {
      S.snap = data && typeof data === 'object' ? data : null;
      S.lastState = Date.now();
      requestRender();
    } else if (type === 'chart') {
      var hh = obj(data);
      S.hist = { prices: arr(hh.prices), equity: arr(hh.equity), markers: arr(hh.markers) };
      chartDirty = true;
    } else if (type === 'log') {
      if (data) addLogs([data], false);
    } else if (type === 'event') {
      onEvent(obj(data));
    } else if (type === 'settings') {
      if (data) { S.settings = normSettings(data.settings || data); if (data.schema) S.schema = data.schema; requestRender(); }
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
        toast('POSITION ERÖFFNET', text || 'Neue Position.', '', 7000);
        Sound.play('open');
        flash();
        break;
      case 'close':
        toast('POSITION GESCHLOSSEN', text || 'Position geschlossen.', pr > 0 ? 'up' : pr < 0 ? 'down' : '', 8000);
        Sound.play(pr > 0 ? 'win' : pr < 0 ? 'loss' : 'info');
        flash();
        break;
      case 'halt':
        toast('HANDEL ANGEHALTEN', text, 'warn', 15000);
        Sound.play('alarm');
        break;
      case 'error':
        toast('FEHLER', text, 'down', 15000);
        alarmLimited(text);
        break;
      case 'timestop':
        toast('ZEIT-STOPP', text, '', 7000);
        Sound.play('info');
        break;
      case 'status':
        /* Statuswechsel stehen bereits in Kopfzeile und Steuerpult – nur Fehler/Halt als Meldung
           (dafür gibt es eigene 'error'/'halt'-Ereignisse), sonst würden bei jedem Start 3–4 Meldungen stapeln. */
        break;
      default:
        if (text) { toast('INFO', text, '', 6000); Sound.play('info'); }
    }
  }

  /* ───────────────────────── Boot-Sequenz ───────────────────────── */
  var bootActive = true, bootLinesDone = false, bootIsConnected = false, bootTimer = null;
  function skipBoot() { finishBoot(); }
  function finishBoot() {
    if (!bootActive) return;
    bootActive = false;
    clearTimeout(bootTimer);
    var b = $('boot');
    b.classList.add('out');
    setTimeout(function () { document.body.classList.remove('booting'); b.classList.remove('out'); }, 380);
    try { sessionStorage.setItem('gs-booted', '1'); } catch (e) { /* egal */ }
    if (!S.connected) showOverlay('lost');
    requestRender();
  }
  function bootConnected() {
    bootIsConnected = true;
    if (bootActive && bootLinesDone) {
      var pre = $('boot-text');
      pre.innerHTML = pre.innerHTML.replace(/<span class="cur">█<\/span>$/, '<span class="ok">OK</span>');
      Sound.play('boot');
      bootTimer = setTimeout(finishBoot, 260);
    }
  }
  (function boot() {
    var reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var seen = false;
    try { seen = sessionStorage.getItem('gs-booted') === '1'; } catch (e) { /* egal */ }
    if (reduced || seen) { bootActive = false; document.body.classList.remove('booting'); return; }
    var lines = [
      'GOLD SCALPER TERMINAL  ·  BIOS V2.6',
      '(C) 1987–2026  XAU/USD HOCHFREQUENZ-SYSTEME',
      '',
      'SPEICHERTEST ............ 640 KB  <span class="ok">OK</span>',
      'PHOSPHOR-RÖHRE .......... WARM    <span class="ok">OK</span>',
      'KURS-MODEM .............. 56K     <span class="ok">OK</span>',
      'SICHERHEITS-TOKEN ....... ' + (TOKEN ? 'GELADEN <span class="ok">OK</span>' : '<span style="color:var(--down)">FEHLT</span>'),
      '',
      'VERBINDE MIT BOT-SERVER ' + esc(location.host || '127.0.0.1') + ' … '
    ];
    var pre = $('boot-text'), i = 0;
    $('boot').addEventListener('click', skipBoot);
    function next() {
      if (!bootActive) return;
      if (i < lines.length) {
        pre.innerHTML = lines.slice(0, ++i).join('\n') + '<span class="cur">█</span>';
        bootTimer = setTimeout(next, i === lines.length ? 120 : 85);
        return;
      }
      bootLinesDone = true;
      if (bootIsConnected) bootConnected();
      else bootTimer = setTimeout(finishBoot, 2200);
    }
    next();
  })();

  /* ───────────────────────── Nur EIN aktives Fenster ─────────────────────────
     Jeder Doppelklick auf die App öffnet ein neues Fenster. Das neue meldet sich hier; ältere
     Fenster schließen sich (bzw. schalten ihre Töne stumm), damit Pieptöne nicht doppelt kommen. */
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
      /* App-Fenster (--app) ohne Verlauf lassen sich schließen; offene Dialoge (z. B. SETUP) nie wegwerfen */
      if (!modals.length && history.length <= 1) {
        try { window.close(); } catch (e) { /* egal */ }
      }
      setTimeout(function () {
        toast('NEUES FENSTER', 'Gold Scalper wurde in einem neuen Fenster geöffnet – hier sind die Töne aus. ' +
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
