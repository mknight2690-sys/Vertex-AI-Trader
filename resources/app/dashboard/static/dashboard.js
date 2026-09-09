/**
 * VERTEX AI Trader — Dashboard JS
 * Websocket-based real-time polling, charts, and UI updates
 */
const WS_URL = 'ws://127.0.0.1:18080/ws';
const REST_API = '/api/state';
const REFRESH_MS = 250;
const WS_TIMEOUT_MS = 30000;
const STARTUP_LOADER_TIMEOUT_MS = 4000;

const TF_RANGES = {
  '1H': 3600 * 1000,
  '1D': 24 * 3600 * 1000,
  '1W': 7 * 24 * 3600 * 1000,
  '1M': 30 * 24 * 3600 * 1000,
  'ALL': Infinity,
};

let ws = null;
let wsTimer = null;
let reconnectAttempts = 0;
let lastData = null;
let renderTimers = {};
let chartRange = '1H'; // '1H' | '1D' | '1W' | '1M' | 'ALL'

const VOICE_STORAGE_KEY = 'vertex_voice_announcer_on';

const VoiceAnnouncer = (() => {
  let enabled = false;
  let voice = null;
  let lastSpokenKey = '';
  let lastSpokenAt = 0;
  let lastRunning = null;
  const seenActivity = new Set();
  let primed = false;

  const FEMALE_HINTS = [
    'samantha', 'victoria', 'karen', 'moira', 'tessa', 'fiona', 'veena',
    'zira', 'aria', 'jenny', 'sara', 'sonia', 'natasha', 'catherine',
    'google uk english female', 'google us english female', 'female',
    'susan', 'hazel', 'linda', 'heather', 'allison', 'ava', 'emma',
  ];

  // Global error handler to ensure loader dismisses
window.addEventListener('error', (e) => {
    console.warn('[DASHBOARD] JS error:', e.message);
    document.body.classList.remove('is-startup-loading');
});
window.addEventListener('unhandledrejection', (e) => {
    console.warn('[DASHBOARD] Unhandled rejection:', e.reason);
    document.body.classList.remove('is-startup-loading');
});

// Ensure loader dismisses after timeout regardless of errors
setTimeout(() => {
    document.body.classList.remove('is-startup-loading');
}, 4000);

function pickSexyVoice() {
    if (!('speechSynthesis' in window)) return null;
    const voices = window.speechSynthesis.getVoices() || [];
    if (!voices.length) return null;
    const scored = voices.map((v) => {
      const name = `${v.name} ${v.lang}`.toLowerCase();
      let score = 0;
      if (/en(-|_)?(us|gb|au|ie|za)?/.test(v.lang.toLowerCase()) || name.includes('english')) score += 40;
      for (const hint of FEMALE_HINTS) {
        if (name.includes(hint)) score += 55;
      }
      if (/neural|natural|premium|enhanced|online/.test(name)) score += 12;
      if (/male|david|mark|george|daniel|thomas|james|guy/.test(name)) score -= 80;
      return { v, score };
    }).sort((a, b) => b.score - a.score);
    return scored[0]?.score > 0 ? scored[0].v : (voices.find(v => /en/i.test(v.lang)) || voices[0]);
  }

  function refreshVoice() {
    voice = pickSexyVoice();
  }

  function setEnabled(on, { announce = true } = {}) {
    enabled = !!on;
    try { localStorage.setItem(VOICE_STORAGE_KEY, enabled ? '1' : '0'); } catch (_) {}
    syncButton();
    if (enabled) {
      const entries = lastData?.trader_activity_log || [];
      for (const entry of entries.slice(0, 40)) {
        const key = activityKey(entry);
        if (key) seenActivity.add(key);
      }
      refreshVoice();
      unlock();
      if (announce) speak("Voice on, darling. I'll keep you posted on every move.", { force: true });
    } else if ('speechSynthesis' in window) {
      window.speechSynthesis.cancel();
    }
  }

  function syncButton() {
    const btn = $('voiceAnnouncerBtn');
    if (!btn) return;
    btn.classList.toggle('on', enabled);
    btn.setAttribute('aria-pressed', enabled ? 'true' : 'false');
    const label = btn.querySelector('.voice-toggle-label');
    if (label) label.textContent = enabled ? 'Voice On' : 'Voice Off';
  }

  function unlock() {
    if (primed || !('speechSynthesis' in window)) return;
    try {
      const u = new SpeechSynthesisUtterance(' ');
      u.volume = 0;
      window.speechSynthesis.speak(u);
      window.speechSynthesis.cancel();
      primed = true;
    } catch (_) {}
  }

  function speak(text, { force = false, priority = false } = {}) {
    if (!enabled || !text || !('speechSynthesis' in window)) return;
    const clean = String(text).replace(/\s+/g, ' ').trim();
    if (!clean) return;
    const now = Date.now();
    const key = clean.toLowerCase();
    if (!force && key === lastSpokenKey && now - lastSpokenAt < 8000) return;
    if (!force && now - lastSpokenAt < 1200 && !priority) return;
    lastSpokenKey = key;
    lastSpokenAt = now;
    refreshVoice();
    if (priority) window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(clean);
    if (voice) u.voice = voice;
    u.rate = 0.9;
    u.pitch = 1.05;
    u.volume = 1;
    window.speechSynthesis.speak(u);
  }

  function symbolTalk(sym) {
    return String(sym || '')
      .replace(/-USDT$/i, '')
      .replace(/-/g, ' ')
      .trim() || 'the market';
  }

  function lineFromActivity(entry) {
    if (!entry) return '';
    const type = String(entry.type || '').toLowerCase();
    const msg = String(entry.message || '');
    const sym = symbolTalk(entry.symbol);
    const side = String(entry.side || '').toLowerCase();
    const sideWord = side === 'buy' || side === 'long' ? 'long' : side === 'sell' || side === 'short' ? 'short' : '';

    if (type === 'exec' || /entered|open filled/i.test(msg)) {
      const m = msg.match(/sz[=:\s]?([\d.]+)/i);
      const sz = m ? m[1] : '';
      if (/short/i.test(msg) || sideWord === 'short') return `Mmm, short ${sym}${sz ? `, size ${sz}` : ''}. Let's make it hurt for the bulls.`;
      if (/long/i.test(msg) || sideWord === 'long') return `Going long ${sym}${sz ? `, size ${sz}` : ''}. Ride it with me.`;
      return `Fresh fill on ${sym}.`;
    }
    if (type === 'tp' || /\btp\b|take profit|hit tp/i.test(msg)) return `Take profit on ${sym}. That's how we do it.`;
    if (type === 'sl' || /\bsl\b|stop loss|hit sl/i.test(msg)) return `Stop loss on ${sym}. Cut clean, stay dangerous.`;
    if (type === 'closed' || /closed|exit/i.test(msg)) {
      const pnl = entry.execPnl;
      if (pnl != null && Number(pnl) > 0) return `Closed ${sym} green. Pocketed ${formatUsd(pnl)}.`;
      if (pnl != null && Number(pnl) < 0) return `Closed ${sym}. Small scratch, ${formatUsd(pnl)}.`;
      return `Position closed on ${sym}.`;
    }
    if (type === 'error' && /order rejected|insufficient|analysis error/i.test(msg)) {
      if (/order rejected|insufficient/i.test(msg)) return `Order blocked on ${sym || 'that pair'}.`;
      return '';
    }
    if (type === 'system' && /started \(LIVE\)|TRADER started/i.test(msg)) return "Trading is live. I'm watching every candle for you.";
    if (type === 'system' && /stopped/i.test(msg)) return 'Trading paused. Positions are still breathing.';
    return '';
  }

  function activityKey(entry) {
    return `${entry?.loggedAt || ''}|${entry?.type || ''}|${entry?.message || ''}`;
  }

  let spokenKeys = new Set();

  function onDashboardUpdate(data) {
    if (!data) return;
    const entries = data?.trader_activity_log || [];

    if (!enabled) {
      for (const entry of entries.slice(0, 40)) {
        const key = activityKey(entry);
        if (key) seenActivity.add(key);
      }
      lastRunning = !!data?.agent_state?.is_running;
      return;
    }

    const running = !!data?.agent_state?.is_running;
    if (lastRunning === null) {
      lastRunning = running;
    } else if (running !== lastRunning) {
      speak(running ? "We're live, baby. Scanning the board." : 'Paused. Soft stop — positions stay open.', { priority: true });
      lastRunning = running;
    }

    for (const entry of entries.slice(0, 8).reverse()) {
      const key = activityKey(entry);
      if (!key || seenActivity.has(key) || spokenKeys.has(key)) continue;
      seenActivity.add(key);
      spokenKeys.add(key);
      if (spokenKeys.size > 300) spokenKeys = new Set([...spokenKeys].slice(-150));
      if (seenActivity.size > 400) {
        const drop = [...seenActivity].slice(0, 120);
        drop.forEach((k) => seenActivity.delete(k));
      }
      const line = lineFromActivity(entry);
      if (line) speak(line);
    }
  }

  function init() {
    enabled = false;
    try { enabled = localStorage.getItem(VOICE_STORAGE_KEY) === '1'; } catch (_) {}
    syncButton();
    if ('speechSynthesis' in window) {
      refreshVoice();
      window.speechSynthesis.onvoiceschanged = refreshVoice;
    }
    const btn = $('voiceAnnouncerBtn');
    if (btn) btn.addEventListener('click', () => setEnabled(!enabled));
  }

  return { init, onDashboardUpdate, setEnabled, get enabled() { return enabled; } };
})();

function $(id) { return document.getElementById(id); }

function formatUsd(value) {
  const num = Number(value) || 0;
  const abs = Math.abs(num);
  let formatted;
  if (abs >= 1000) formatted = abs.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  else if (abs >= 1) formatted = abs.toFixed(2);
  else formatted = abs.toFixed(4);
  return `${num < 0 ? '-' : ''}$${formatted}`;
}

function formatPercent(value) {
  const num = Number(value) || 0;
  return `${num >= 0 ? '+' : ''}${num.toFixed(2)}%`;
}

function directionClass(value) {
  return (Number(value) || 0) >= 0 ? 'positive' : 'negative';
}

function pnlClass(value) {
  const num = Number(value) || 0;
  if (num > 0) return 'positive';
  if (num < 0) return 'negative';
  return 'zero';
}

function showStatus(message, kind = 'info', ms = 4000) {
  const existing = document.querySelector('.status-banner');
  if (existing) existing.remove();
  const banner = document.createElement('div');
  banner.className = `status-banner ${kind}`;
  banner.textContent = message;
  document.body.appendChild(banner);
  requestAnimationFrame(() => banner.classList.add('visible'));
  setTimeout(() => {
    banner.classList.remove('visible');
    setTimeout(() => banner.remove(), 320);
  }, ms);
}

function createStars() {
  const container = $('stars');
  if (!container) return;
  container.innerHTML = '';
  for (let i = 0; i < 90; i++) {
    const star = document.createElement('div');
    star.className = 'star';
    star.style.left = `${Math.random() * 150 - 50}%`;
    star.style.top = `${Math.random() * 200}vh`;
    const size = Math.random() > 0.7 ? '4px' : Math.random() > 0.4 ? '2px' : '1px';
    star.style.width = size;
    star.style.height = size;
    star.style.opacity = `${0.2 + Math.random() * 0.6}`;
    star.style.animationDuration = `${30 + Math.random() * 40}s`;
    star.style.animationDelay = `${-(Math.random() * 60)}s`;
    container.appendChild(star);
  }
}

class SectionRenderer {
  constructor(name, renderFn, debounceMs = 50) {
    this.name = name;
    this.renderFn = renderFn;
    this.debounceMs = debounceMs;
    this.lastFingerprint = null;
  }
  render(data) {
    const fp = JSON.stringify(data);
    if (fp === this.lastFingerprint) return;
    this.lastFingerprint = fp;
    if (renderTimers[this.name]) clearTimeout(renderTimers[this.name]);
    renderTimers[this.name] = setTimeout(() => this.renderFn(data), this.debounceMs);
  }
}

function safeNumber(value, fallback = 0) {
  const n = Number(value);
  return Number.isFinite(n) ? n : fallback;
}

function resampleEquity(history, rangeKey = 'ALL') {
  const points = (history || [])
    .map(p => ({ at: Number(p.at || 0), equity: Number(p.equity || 0) }))
    .filter(p => Number.isFinite(p.at) && p.at > 0 && Number.isFinite(p.equity) && p.equity > 0)
    .sort((a, b) => a.at - b.at);
  if (!points.length) return [];

  let sliced = points;
  if (rangeKey !== 'ALL') {
    const win = TF_RANGES[rangeKey];
    if (win && win !== Infinity && win > 0) {
      const latestAt = points[points.length - 1].at;
      const cutoff = latestAt - win;
      let startIdx = points.findIndex(p => p.at >= cutoff);
      if (startIdx < 0) return points.slice(-2);
      if (startIdx > 0) startIdx -= 1;
      sliced = points.slice(startIdx);
      if (!sliced.length) sliced = points.slice(-2);
    }
  } else {
    sliced = points.slice(-5000);
  }

  const bucketMs = ({
    '1H': 20_000,
    '1D': 2 * 60_000,
    '1W': 10 * 60_000,
    '1M': 30 * 60_000,
    'ALL': 60_000,
  })[rangeKey] || 60_000;

  if (sliced.length <= 240) return sliced;
  const buckets = new Map();
  for (const p of sliced) {
    const key = Math.floor(p.at / bucketMs);
    buckets.set(key, p);
  }
  const out = Array.from(buckets.values()).sort((a, b) => a.at - b.at);
  if (out[0] !== sliced[0]) out.unshift(sliced[0]);
  if (out[out.length - 1] !== sliced[sliced.length - 1]) out.push(sliced[sliced.length - 1]);
  return out;
}

function setMetricCard(elId, tag, valueText, valueClass = '') {
  const el = $(elId);
  if (!el) return;
  el.innerHTML = `<div class="metric-row"><span class="metric-tag">${tag}</span><span class="metric-number ${valueClass}">${valueText}</span></div>`;
}

function clearMetricCard(elId) {
  const el = $(elId);
  if (!el) return;
  el.innerHTML = `<div class="metric-row"><span class="metric-tag">—</span><span class="metric-number">—</span></div>`;
}

let _unrealizedDisplay = null;
let _unrealizedAnim = null;

function slideUnrealized(target) {
  const next = Number(target) || 0;
  if (_unrealizedDisplay === null || !Number.isFinite(_unrealizedDisplay)) {
    _unrealizedDisplay = next;
    setMetricCard('unrealizedPnlCard', 'USDT', formatUsd(next), pnlClass(next));
    return;
  }
  if (Math.abs(next - _unrealizedDisplay) < 1e-9) {
    setMetricCard('unrealizedPnlCard', 'USDT', formatUsd(next), pnlClass(next));
    return;
  }
  if (_unrealizedAnim) cancelAnimationFrame(_unrealizedAnim);
  const from = _unrealizedDisplay;
  const start = performance.now();
  const dur = Math.min(REFRESH_MS, 420);
  const step = (now) => {
    const t = Math.min(1, (now - start) / dur);
    const eased = 1 - Math.pow(1 - t, 3);
    const cur = from + (next - from) * eased;
    _unrealizedDisplay = cur;
    setMetricCard('unrealizedPnlCard', 'USDT', formatUsd(cur), pnlClass(cur));
    if (t < 1) {
      _unrealizedAnim = requestAnimationFrame(step);
    } else {
      _unrealizedDisplay = next;
      _unrealizedAnim = null;
      setMetricCard('unrealizedPnlCard', 'USDT', formatUsd(next), pnlClass(next));
    }
  };
  _unrealizedAnim = requestAnimationFrame(step);
}

function renderMetricCards(account) {
  const equity = safeNumber(account?.total_equity ?? account?.totalEquity, 0);
  const available = safeNumber(account?.available_balance ?? account?.availBal, 0);
  const margin = safeNumber(account?.total_margin, 0);
  const dailyPnl = safeNumber(lastData?.sliding_pnl, 0);
  const unrealized = safeNumber(lastData?.unrealized_pnl, 0);

  if (!equity && !available) {
    clearMetricCard('accountValueCard');
    clearMetricCard('accountBalanceCard');
  } else {
    setMetricCard('accountValueCard', 'USDT', formatUsd(equity));
    setMetricCard('accountBalanceCard', 'USDT', formatUsd(available));
  }
  setMetricCard('exposureCard', 'USDT', formatUsd(margin));
  setMetricCard('dailyPnlCard', 'USDT', formatUsd(dailyPnl), pnlClass(dailyPnl));
  slideUnrealized(unrealized);
  const tradesToday = safeNumber(lastData?.agent_state?.trades_today, 0);
  const hourlyTp = safeNumber(lastData?.agent_state?.hourly_tp_hits, 0);
  setMetricCard('tradesTodayCard', '#', String(tradesToday));
  setMetricCard('hourlyTpHitsCard', 'TP', String(hourlyTp), hourlyTp >= 3 ? 'positive' : '');
}

function renderOpenPositions(positions) {
  const tbody = $('openPositionsBody');
  if (!tbody) return;
  if (!positions || !positions.length) {
    tbody.innerHTML = '<tr><td colspan="9" class="empty-cell">No open positions</td></tr>';
    return;
  }
  const rows = positions.map(pos => {
    const pnl = safeNumber(pos.unrealized_pnl ?? pos.unrealizedPnl ?? 0, 0);
    const pnlClass_val = pnlClass(pnl);
    const lev = safeNumber(pos.leverage ?? pos.lever, 1, 1);
    const entry = safeNumber(pos.entry_price ?? pos.averagePrice, 0);
    const mark = safeNumber(pos.mark_price ?? pos.markPrice, 0);
    const liq = safeNumber(pos.liquidation_price ?? pos.liquidationPrice, 0);
    const size = safeNumber(pos.size ?? pos.positions, 0);
    let margin = safeNumber(pos.margin ?? pos.marginPosition ?? pos.imr, 0);
    if ((!Number.isFinite(margin) || margin <= 0) && safeNumber(pos.notional, 0) > 0 && lev > 0) {
      margin = safeNumber(pos.notional, 0) / lev;
    }
    return `<tr>
      <td class="font-mono">${pos.symbol||'UNKNOWN'}</td>
      <td><span class="side-pill ${pos.side==='long'?'side-long':'side-short'}">${pos.side||'?'}</span></td>
      <td>${size}</td>
      <td>${entry ? entry.toFixed(4) : '—'}</td>
      <td>${mark ? mark.toFixed(4) : '—'}</td>
      <td title="Out-of-pocket isolated margin">${margin > 0 ? formatUsd(margin) : '—'}</td>
      <td class="${pnlClass_val}">${formatUsd(pnl)}</td>
      <td>${lev}x</td>
      <td>${liq ? liq.toFixed(4) : '—'}</td>
    </tr>`;
  });
  tbody.innerHTML = rows.join('');
}

function renderClosedTrades(trades) {
  const tbody = $('closedTradesBody');
  if (!tbody) return;
  if (!trades || !trades.length) {
    tbody.innerHTML = '<tr><td colspan="9" class="empty-cell">No closed trades in 48h</td></tr>';
    return;
  }
  const rows = trades.map(t => {
    const time = new Date(t.closedAt || t.closed_at || Date.now()).toLocaleTimeString();
    const cls = pnlClass(t.pnlUsd || 0);
    const margin = Number(t.margin || 0);
    return `<tr>
      <td class="font-mono">${t.contract||'UNKNOWN'}</td>
      <td><span class="side-pill ${t.side==='long'?'side-long':'side-short'}">${t.side}</span></td>
      <td>${(t.entryPrice||0).toFixed(4)}</td>
      <td>${(t.exitPrice||0).toFixed(4)}</td>
      <td title="Out-of-pocket margin at entry">${margin > 0 ? formatUsd(margin) : '—'}</td>
      <td class="${cls}">${formatUsd(t.pnlUsd||0)}</td>
      <td class="${cls}">${formatPercent((t.pnlPct||0)*100)}</td>
      <td>${t.reason||t.closeReason||'-'}</td>
      <td>${time}</td>
    </tr>`;
  });
  tbody.innerHTML = rows.join('');
}

function renderActivity(entries) {
  const container = $('activityLog');
  if (!container) return;
  if (!entries || !entries.length) {
    container.innerHTML = '<div class="empty-state">No recent activity</div>';
    return;
  }
  const items = entries.slice(0, 40).map(e => {
    const time = new Date(e.loggedAt || Date.now()).toLocaleTimeString();
    const t = String(e.type || '').toLowerCase();
    const icon = t === 'system' ? '⚙️'
      : t === 'exec' ? '🔨'
      : t === 'decision' || t === 'learn' || t === 'research' ? '🧠'
      : t === 'tp' || t === 'closed' ? '✅'
      : t === 'sl' ? '🛑'
      : t === 'error' ? '⚠️'
      : '📋';
    const msg = String(e.message || '').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    return `<div class="activity-item">
      <span class="activity-time">${time}</span>
      <span class="activity-icon">${icon}</span>
      <span class="activity-msg" title="${msg}">${msg}</span>
      ${e.execPnl !== undefined && e.execPnl !== null ? `<span class="activity-pnl ${pnlClass(e.execPnl)}">${formatUsd(e.execPnl)}</span>` : ''}
    </div>`;
  });
  container.innerHTML = items.join('');
}

function renderSyncInsights(insights) {
  const container = $('syncInsightList');
  if (!container) return;
  if (!insights || !insights.length) {
    container.innerHTML = '';
    return;
  }
  container.innerHTML = insights.map(i => `<span class="sync-chip ${i.class||'info'}">${i.text}</span>`).join(' ');
}

function renderLivePill(agentRunning) {
  const pill = $('livePill');
  const label = pill?.querySelector('.live-pill-label') || pill;
  if (agentRunning) {
    if (label) label.textContent = 'LIVE';
    if (pill) pill.className = 'live-pill';
  } else {
    if (label) label.textContent = 'OFFLINE';
    if (pill) pill.className = 'live-pill offline';
  }
  const toggleBtn = $('toggleTradingBtn');
  if (!toggleBtn) return;
  const btnLabel = toggleBtn.querySelector('.toggle-trading-label') || toggleBtn;
  btnLabel.textContent = agentRunning ? 'Stop Trading' : 'Start Trading';
  toggleBtn.classList.toggle('running', agentRunning);
  toggleBtn.setAttribute('aria-pressed', agentRunning ? 'true' : 'false');
}

function renderSecondaryMeta(state) {
  const meta = $('metaLineSecondary');
  if (!meta) return;
  const agent = state?.agent_state || {};
  const parts = [];
  if (agent.is_running) parts.push(`Trading: <span class="meta-tag positive">Active</span>`);
  else parts.push(`Trading: <span class="meta-tag warning">Paused</span>`);
  const feed = state?.meta?.data_feed || 'live';
  parts.push(`Feed: <span class="meta-tag positive">${feed === 'live' ? 'Live market' : feed}</span>`);
  if (agent.account_connected) parts.push(`API: <span class="meta-tag positive">Connected</span>`);
  else parts.push(`API: <span class="meta-tag warning">Syncing</span>`);
  const liveEq = safeNumber(state?.account?.total_equity ?? state?.account?.totalEquity ?? agent.starting_equity ?? state?.meta?.starting_equity, 0);
  const universe = safeNumber(agent.universe_size || state?.meta?.universe_size, 0);
  const eqTxt = liveEq >= 10 ? liveEq.toFixed(2) : liveEq.toFixed(4);
  parts.push(`Equity: <span class="meta-tag positive">$${eqTxt} USDT</span>`);
  if (universe) parts.push(`Universe: <span class="meta-tag positive">${universe}</span>`);
  meta.innerHTML = parts.join(' | ');
}

function renderMetaSync(state) {
  const meta = $('metaLineSync');
  if (!meta) return;
  const agent = state?.agent_state || {};
  meta.textContent = `Status: ${agent.is_running ? 'Running' : 'Stopped'} | Account: ${agent.account_connected ? 'Connected' : 'Not connected'} | Positions: ${safeNumber(agent.positions_count, 0)} | Range: ${chartRange}`;
}

function updateDashboard(data) {
  lastData = data;
  const agentState = data?.agent_state || {};
  try {
    const account = data?.account || {};
    renderMetricCards(account);
    renderOpenPositions(data?.positions || []);
    renderClosedTrades(data?.closed_trades_48h || []);
    renderActivity(data?.trader_activity_log || []);
    renderSyncInsights(data?.sync_insights || []);
    const primary = $('metaLinePrimary');
    if (primary) primary.textContent = `Exchange: BloFin | Live market data | Full USDT universe`;
    renderLivePill(agentState.is_running || false);
    renderSecondaryMeta(data);
    renderMetaSync(data);
    renderEquityChart(
      data?.equity_history || [],
      chartRange,
      safeNumber(account?.total_equity ?? account?.totalEquity, 0) || null,
    );
    VoiceAnnouncer.onDashboardUpdate(data);
  } catch (err) {
    console.error('Dashboard render error:', err);
  } finally {
    document.body.classList.remove('is-startup-loading');
  }
}

let _equityDisplay = null;
let _equityAnim = null;
let _equityHit = null;
let _equityHoverBound = false;
let _equityHoverAt = null;

function slideEquityValue(target) {
  const next = Number(target) || 0;
  const el = $('equityChartValue');
  if (!el) return;
  if (_equityDisplay === null || !Number.isFinite(_equityDisplay)) {
    _equityDisplay = next;
    el.textContent = formatUsd(next);
    return;
  }
  if (Math.abs(next - _equityDisplay) < 1e-9) {
    el.textContent = formatUsd(next);
    return;
  }
  if (_equityAnim) cancelAnimationFrame(_equityAnim);
  const from = _equityDisplay;
  const start = performance.now();
  const dur = Math.min(REFRESH_MS, 420);
  const step = (now) => {
    const t = Math.min(1, (now - start) / dur);
    const eased = 1 - Math.pow(1 - t, 3);
    const cur = from + (next - from) * eased;
    _equityDisplay = cur;
    el.textContent = formatUsd(cur);
    if (t < 1) {
      _equityAnim = requestAnimationFrame(step);
    } else {
      _equityDisplay = next;
      _equityAnim = null;
      el.textContent = formatUsd(next);
    }
  };
  _equityAnim = requestAnimationFrame(step);
}

function formatHoverTime(ms) {
  try {
    return new Date(ms).toLocaleString(undefined, {
      month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit',
    });
  } catch (_) {
    return '';
  }
}

function equityWindowBounds(rangeKey, points, liveAt = null) {
  const latestData = points.length ? Number(points[points.length - 1].at) : 0;
  const t1 = Math.max(latestData, Number(liveAt) || 0, Date.now());
  const win = TF_RANGES[rangeKey];
  if (!win || !Number.isFinite(win)) {
    const t0 = points.length ? Number(points[0].at) : t1 - 60_000;
    return { t0: Math.min(t0, t1 - 1), t1 };
  }
  return { t0: t1 - win, t1 };
}

function niceTimeStep(spanMs) {
  const candidates = [
    15_000, 30_000, 60_000, 2 * 60_000, 5 * 60_000, 10 * 60_000, 15 * 60_000, 30 * 60_000,
    60 * 60_000, 2 * 60 * 60_000, 3 * 60 * 60_000, 4 * 60 * 60_000, 6 * 60 * 60_000, 12 * 60 * 60_000,
    24 * 60 * 60_000, 2 * 24 * 60 * 60_000, 3 * 24 * 60 * 60_000, 7 * 24 * 60 * 60_000,
    14 * 24 * 60 * 60_000, 30 * 24 * 60 * 60_000,
  ];
  const target = Math.max(1, spanMs / 4);
  for (const step of candidates) {
    if (step >= target) return step;
  }
  return candidates[candidates.length - 1];
}

function formatAxisTime(ms, rangeKey, spanMs = null) {
  const d = new Date(ms);
  const span = spanMs != null ? spanMs : (TF_RANGES[rangeKey] || 0);
  try {
    if (rangeKey === '1H' || (rangeKey === 'ALL' && span <= 2 * 60 * 60_000)) return d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
    if (rangeKey === '1D' || (rangeKey === 'ALL' && span <= 36 * 60 * 60_000)) return d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
    if (rangeKey === '1W' || rangeKey === '1M' || (rangeKey === 'ALL' && span <= 90 * 24 * 60 * 60_000)) return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
    return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
  } catch (_) {
    return '';
  }
}

function axisTickTimes(t0, t1, rangeKey) {
  const span = Math.max(1, t1 - t0);
  const fixed = {
    '1H': 15 * 60_000,
    '1D': 4 * 3600_000,
    '1W': 24 * 3600_000,
    '1M': 5 * 24 * 3600_000,
  }[rangeKey];
  const step = fixed || niceTimeStep(span);
  const ticks = [];
  let cursor = Math.ceil(t0 / step) * step;
  if (cursor - t0 < step * 0.15) cursor += step;
  while (cursor < t1 - step * 0.15 && ticks.length < 6) {
    ticks.push(cursor);
    cursor += step;
  }
  const minGap = step * 0.35;
  if (!ticks.length || ticks[0] - t0 >= minGap) ticks.unshift(t0);
  if (!ticks.length || t1 - ticks[ticks.length - 1] >= minGap) ticks.push(t1);
  const out = [];
  for (const at of ticks) {
    if (!out.length || at - out[out.length - 1] >= step * 0.25) out.push(at);
  }
  return out.slice(0, 7);
}

function bindEquityChartHover() {
  if (_equityHoverBound) return;
  const canvas = $('equityChartCanvas');
  const tip = $('equityChartHover');
  if (!canvas || !tip) return;
  _equityHoverBound = true;

  const hide = () => {
    tip.style.display = 'none';
    _equityHoverAt = null;
    if (_equityHit) drawEquityChartScene(_equityHit, null);
  };

  canvas.addEventListener('mouseleave', hide);
  canvas.addEventListener('mousemove', (evt) => {
    if (!_equityHit || !_equityHit.points || !_equityHit.points.length) return;
    const rect = canvas.getBoundingClientRect();
    const scaleX = canvas.width / Math.max(rect.width, 1);
    const scaleY = canvas.height / Math.max(rect.height, 1);
    const x = (evt.clientX - rect.left) * scaleX;
    const { points, padding, t0, tSpan, chartW, xAt, yAt } = _equityHit;
    const plotX = Math.min(padding.left + chartW, Math.max(padding.left, x));
    const ratio = (plotX - padding.left) / Math.max(chartW, 1);
    const targetAt = t0 + ratio * tSpan;
    let best = 0;
    let bestDist = Infinity;
    for (let i = 0; i < points.length; i++) {
      const d = Math.abs(Number(points[i].at) - targetAt);
      if (d < bestDist) { bestDist = d; best = i; }
    }
    const p = points[best];
    const px = xAt(Number(p.at));
    const py = yAt(Number(p.equity || 0));
    _equityHoverAt = Number(p.at);
    drawEquityChartScene(_equityHit, { index: best, x: px, y: py });
    tip.innerHTML = `<div class="eq-hover-val">${formatUsd(Number(p.equity || 0))}</div><div class="eq-hover-time">${formatHoverTime(Number(p.at))}</div>`;
    tip.style.display = 'block';
    tip.style.left = `${px / scaleX}px`;
    tip.style.top = `${py / scaleY}px`;
  });
}

function drawEquityChartScene(hit, hover) {
  const canvas = $('equityChartCanvas');
  if (!canvas || !hit) return;
  const ctx = canvas.getContext('2d');
  const { points, equities, times, padding, chartW, chartH, w, h, min, yRange, t0, t1, xAt, yAt, rangeKey } = hit;

  ctx.clearRect(0, 0, w, h);
  ctx.strokeStyle = '#1e2633';
  ctx.lineWidth = 1;
  for (let i = 0; i < 5; i++) {
    const y = padding.top + (chartH / 4) * i;
    ctx.beginPath(); ctx.moveTo(padding.left, y); ctx.lineTo(padding.left + chartW, y); ctx.stroke();
  }
  const ticks = axisTickTimes(t0, t1, rangeKey || 'ALL');
  ctx.strokeStyle = 'rgba(30, 38, 51, 0.85)';
  for (const at of ticks) {
    const x = xAt(at);
    if (x < padding.left || x > padding.left + chartW) continue;
    ctx.beginPath(); ctx.moveTo(x, padding.top); ctx.lineTo(x, padding.top + chartH); ctx.stroke();
  }
  if (points.length) {
    ctx.beginPath(); ctx.strokeStyle = '#00d084'; ctx.lineWidth = 2; ctx.lineJoin = 'round';
    let firstX = null; let lastX = null;
    points.forEach((p, i) => {
      const at = times[i];
      if (at < t0 || at > t1) return;
      const x = xAt(at);
      const y = yAt(equities[i]);
      if (firstX == null) { ctx.moveTo(x, y); firstX = x; } else ctx.lineTo(x, y);
      lastX = x;
    });
    if (firstX != null && lastX != null) {
      ctx.stroke();
      const baseY = padding.top + chartH;
      ctx.lineTo(lastX, baseY); ctx.lineTo(firstX, baseY); ctx.closePath();
      const gradient = ctx.createLinearGradient(0, padding.top, 0, baseY);
      gradient.addColorStop(0, 'rgba(0, 208, 132, 0.25)');
      gradient.addColorStop(1, 'rgba(0, 208, 132, 0.0)');
      ctx.fillStyle = gradient; ctx.fill();
    }
  }
  ctx.fillStyle = '#9aa4b2'; ctx.font = '10px system-ui'; ctx.textAlign = 'right';
  for (let i = 0; i <= 4; i++) {
    const val = min + (yRange / 4) * (4 - i);
    const y = padding.top + (chartH / 4) * i;
    ctx.fillText('$' + val.toFixed(2), padding.left - 5, y + 3);
  }
  ctx.textAlign = 'center'; ctx.textBaseline = 'top'; ctx.fillStyle = '#7d8796';
  const labelY = padding.top + chartH + 6;
  const spanMs = Math.max(1, t1 - t0);
  const seenLabels = new Set();
  ticks.forEach((at, i) => {
    const x = xAt(at);
    if (x < padding.left - 2 || x > padding.left + chartW + 2) return;
    const label = formatAxisTime(at, rangeKey || 'ALL', spanMs);
    if (!label || seenLabels.has(label)) return;
    seenLabels.add(label);
    if (i === 0) ctx.textAlign = 'left'; else if (i === ticks.length - 1) ctx.textAlign = 'right'; else ctx.textAlign = 'center';
    ctx.fillText(label, x, labelY);
  });
  if (hover) {
    ctx.strokeStyle = 'rgba(255,255,255,0.25)'; ctx.lineWidth = 1; ctx.setLineDash([4, 4]);
    ctx.beginPath(); ctx.moveTo(hover.x, padding.top); ctx.lineTo(hover.x, padding.top + chartH); ctx.stroke(); ctx.setLineDash([]);
    ctx.beginPath(); ctx.fillStyle = '#00d084'; ctx.arc(hover.x, hover.y, 4.5, 0, Math.PI*2); ctx.fill();
    ctx.strokeStyle = '#04110c'; ctx.lineWidth = 2; ctx.stroke();
  }
}

function renderEquityChart(history, rangeKey = 'ALL', liveEquity = null) {
  const canvas = $('equityChartCanvas');
  if (!canvas) return;
  bindEquityChartHover();
  const points = resampleEquity(history || [], rangeKey);
  const live = Number(liveEquity);
  const hasLive = Number.isFinite(live) && live > 0;

  const rect = canvas.parentElement.getBoundingClientRect();
  canvas.width = rect.width || 900;
  canvas.height = 228;

  if ((!points || points.length < 1) && !hasLive) {
    const ctx = canvas.getContext('2d');
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    const note = $('equityChartRange');
    if (note) note.textContent = `Need more snapshots for ${rangeKey}`;
    const tip = $('equityChartHover');
    if (tip) tip.style.display = 'none';
    return;
  }

  let displayPoints = points && points.length ? points.slice() : [];
  const nowAt = Date.now();
  if (hasLive) {
    if (!displayPoints.length) displayPoints = [{ at: nowAt - 1000, equity: live }, { at: nowAt, equity: live }];
    else {
      const last = displayPoints[displayPoints.length - 1];
      displayPoints = displayPoints.concat([{ at: Math.max(Number(last.at) + 1, nowAt), equity: live }]);
    }
  }

  const { t0, t1 } = equityWindowBounds(rangeKey, displayPoints, nowAt);
  const tSpan = Math.max(1, t1 - t0);
  const w = canvas.width;
  const h = canvas.height;
  const padding = { top: 10, right: 16, bottom: 28, left: 60 };
  const chartW = w - padding.left - padding.right;
  const chartH = h - padding.top - padding.bottom;

  const equities = displayPoints.map(p => Number(p.equity || p.close || 0));
  const times = displayPoints.map(p => Number(p.at || 0));
  const min = Math.min(...equities) * 0.999;
  const max = Math.max(...equities) * 1.001;
  const yRange = max - min || 1;
  const xAt = (at) => padding.left + ((at - t0) / tSpan) * chartW;
  const yAt = (v) => padding.top + chartH - ((v - min) / yRange) * chartH;

  _equityHit = { points: displayPoints, equities, times, padding, chartW, chartH, w, h, min, max, yRange, t0, t1, tSpan, xAt, yAt, rangeKey };

  let hover = null;
  if (_equityHoverAt != null) {
    let best = displayPoints.length - 1; let bestDist = Infinity;
    for (let i = 0; i < displayPoints.length; i++) {
      const d = Math.abs(Number(displayPoints[i].at) - _equityHoverAt);
      if (d < bestDist) { bestDist = d; best = i; }
    }
    hover = { index: best, x: xAt(times[best]), y: yAt(equities[best]) };
    const tip = $('equityChartHover');
    if (tip && tip.style.display !== 'none') {
      tip.innerHTML = `<div class="eq-hover-val">${formatUsd(Number(equities[best]))}</div><div class="eq-hover-time">${formatHoverTime(Number(times[best]))}</div>`;
    }
  }

  drawEquityChartScene(_equityHit, hover);
  const current = hasLive ? live : equities[equities.length - 1];
  slideEquityValue(current);
  const first = equities[0];
  const delta = current - first;
  const pct = first > 0 ? (delta / first) * 100 : 0;
  const sign = delta >= 0 ? '+' : '-';
  const changeEl = $('equityChartChange');
  if (changeEl) {
    changeEl.textContent = `${sign}${formatUsd(Math.abs(delta))} (${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%)`;
    changeEl.className = `growth-change ${pct >= 0 ? 'positive' : 'negative'}`;
  }
  const spanMin = Math.round(tSpan / 60000);
  const spanLabel = spanMin >= 60 ? `${(spanMin / 60).toFixed(spanMin % 60 === 0 ? 0 : 1)}h window` : `${spanMin}m window`;
  const label = rangeKey === 'ALL'
    ? `${displayPoints.length.toLocaleString()} snapshots · ${spanLabel}`
    : `${displayPoints.length.toLocaleString()} pts · ${rangeKey} (${spanLabel})`;
  const rangeEl = $('equityChartRange');
  if (rangeEl) rangeEl.textContent = `${label}, min $${min.toFixed(2)} — max $${max.toFixed(2)}`;
}

function setChartRange(rangeKey) {
  if (!TF_RANGES[rangeKey]) return;
  chartRange = rangeKey;
  document.querySelectorAll('.timeframe-chip').forEach(btn => {
    const on = String(btn.dataset.range || '').toUpperCase() === rangeKey;
    btn.classList.toggle('active', on);
    btn.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  if (lastData?.equity_history?.length || safeNumber(lastData?.account?.total_equity ?? lastData?.account?.totalEquity, 0) > 0) {
    renderEquityChart(
      lastData?.equity_history || [],
      chartRange,
      safeNumber(lastData?.account?.total_equity ?? lastData?.account?.totalEquity, 0) || null,
    );
  } else {
    const note = $('equityChartRange');
    if (note) note.textContent = `No history yet for ${rangeKey}`;
  }
  const meta = $('metaLineSync');
  const agentState = lastData?.agent_state || {};
  if (meta) meta.textContent = `Status: ${agentState.is_running ? 'Running' : 'Stopped'} | Account: ${agentState.account_connected ? 'Connected' : 'Not connected'} | Positions: ${safeNumber(agentState.positions_count, 0)} | Range: ${chartRange}`;
}

async function connectWS() {
  try {
    ws = new WebSocket(WS_URL);
    ws.onopen = () => {
      reconnectAttempts = 0;
      const pill = $('livePill');
      const label = pill?.querySelector('.live-pill-label') || pill;
      if (label) label.textContent = 'SYNCING';
      if (pill) pill.className = 'live-pill syncing';
    };
    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === 'state_update' || msg.type === 'init') updateDashboard(msg.data);
      } catch (_) {}
    };
    ws.onerror = () => { pollREST(); };
    ws.onclose = () => {
      const pill = $('livePill');
      const label = pill?.querySelector('.live-pill-label') || pill;
      if (label) label.textContent = 'RECONNECTING';
      if (pill) pill.className = 'live-pill syncing';
      if (reconnectAttempts < 20) {
        reconnectAttempts++;
        setTimeout(connectWS, 2000);
      }
    };
  } catch (e) {
    setTimeout(connectWS, 3000);
  }
}

let _pollInFlight = false;
async function pollREST() {
  if (_pollInFlight) return;
  _pollInFlight = true;
  try {
    const resp = await fetch(REST_API + `?_t=${Date.now()}`, { cache: 'no-store' });
    if (resp.ok) {
      const data = await resp.json();
      updateDashboard(data);
    }
  } catch (e) {
    // silent
  } finally {
    _pollInFlight = false;
  }
}

async function sendControl(action) {
  try {
    const resp = await fetch(`/api/control/${encodeURIComponent(action)}`, { method: 'POST', cache: 'no-store' });
    if (!resp.ok) {
      const text = await resp.text().catch(() => '');
      console.error('Control failed:', resp.status, text);
      showStatus(`Control failed: ${resp.status}`, 'error');
      return false;
    }
    const data = await resp.json().catch(() => ({}));
    if (data?.message) showStatus(data.message, 'success', 2500);
    return true;
  } catch (e) {
    console.error('Control error:', e);
    showStatus('Control error: backend unreachable', 'error');
    return false;
  }
}

function initControls() {
  const resetBtn = $('resetDashboardLayoutBtn');
  if (resetBtn) {
    resetBtn.addEventListener('click', () => {
      const toast = $('layoutToast');
      if (toast) toast.textContent = 'Layout reset';
      setTimeout(() => { if (toast) toast.textContent = ''; }, 2000);
      showStatus('Layout reset to default', 'info', 2500);
    });
  }

  const toggleBtn = $('toggleTradingBtn');
  if (toggleBtn) {
    toggleBtn.addEventListener('click', async () => {
      const running = !!lastData?.agent_state?.is_running;
      toggleBtn.disabled = true;
      const ok = await sendControl(running ? 'stop' : 'start');
      toggleBtn.disabled = false;
      if (ok && window.electronAPI) {
        try { await window.electronAPI.getBackendStatus?.(); } catch (_) {}
      }
    });
  }

  const tfContainer = $('equityTimeframes');
  if (tfContainer) {
    tfContainer.addEventListener('click', (e) => {
      const btn = e.target.closest('button');
      if (!btn) return;
      const range = String(btn.dataset.range || '').trim().toUpperCase();
      if (range) setChartRange(range);
    });
  }

  const chartCloseBtn = $('chartCloseBtn');
  const chartOverlay = $('chartOverlay');
  if (chartCloseBtn && chartOverlay) {
    chartCloseBtn.addEventListener('click', () => { chartOverlay.style.display = 'none'; });
  }
}

document.addEventListener('DOMContentLoaded', () => {
  createStars();
  initControls();
  VoiceAnnouncer.init();
  document.querySelectorAll('.timeframe-chip').forEach(btn => {
    const on = String(btn.dataset.range || '').toUpperCase() === chartRange;
    btn.classList.toggle('active', on);
    btn.setAttribute('aria-selected', on ? 'true' : 'false');
  });

  // Auto-dismiss startup loader after timeout even if backend is down
  setTimeout(() => {
    document.body.classList.remove('is-startup-loading');
    const loader = document.getElementById('startupLoader');
    if (loader) loader.style.display = 'none';
  }, STARTUP_LOADER_TIMEOUT_MS);

  setInterval(pollREST, REFRESH_MS);
  pollREST();
  try {
    connectWS();
  } catch (e) {
    console.warn('WebSocket init failed; REST polling active', e);
  }

  window.addEventListener('resize', () => {
    if (lastData?.equity_history?.length || safeNumber(lastData?.account?.total_equity ?? lastData?.account?.totalEquity, 0) > 0) {
      renderEquityChart(
        lastData?.equity_history || [],
        chartRange,
        safeNumber(lastData?.account?.total_equity ?? lastData?.account?.totalEquity, 0) || null,
      );
    }
  });

  if (window.electronAPI) {
    window.electronAPI.onToggleVoice((checked) => VoiceAnnouncer.setEnabled(checked, { announce: true }));
    window.electronAPI.onToggleTrading(async () => {
      const running = !!lastData?.agent_state?.is_running;
      const ok = await sendControl(running ? 'stop' : 'start');
      if (ok && window.electronAPI) {
        try { await window.electronAPI.getBackendStatus?.(); } catch (_) {}
      }
    });
    window.electronAPI.onBackendDisconnected(() => {
      const pill = $('livePill');
      const label = pill?.querySelector('.live-pill-label') || pill;
      if (label) label.textContent = 'OFFLINE';
      if (pill) pill.className = 'live-pill offline';
      showStatus('Backend disconnected', 'error', 5000);
    });
    window.electronAPI.onWindowStateChange((state) => {
      if (state.visible === false && VoiceAnnouncer.enabled) console.log('[IPC] Window minimized to tray — voice announcer active');
    });
    window.electronAPI.onSubscriptionExpired(() => {
      showError('Your subscription has expired. Please renew to continue trading.');
      renderLivePill(false);
    });
  }

  function showError(message) {
    const existing = document.querySelector('.error-banner');
    if (existing) existing.remove();
    const banner = document.createElement('div');
    banner.className = 'status-banner error';
    banner.textContent = message;
    document.body.appendChild(banner);
    setTimeout(() => banner.style.opacity = '1', 10);
    setTimeout(() => {
      banner.style.transition = 'opacity 0.3s';
      banner.style.opacity = '0';
      setTimeout(() => banner.remove(), 300);
    }, 5000);
  }
});
