/**
 * VERTEX AI Trader — Dashboard JS
 * Websocket-based real-time polling, charts, and UI updates
 */
const WS_URL = 'ws://127.0.0.1:18080/ws';
const REST_API = '/api/state';
const REFRESH_MS = 500;
const WS_TIMEOUT_MS = 30000;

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
let chartRange = 'ALL'; // '1H' | '1D' | '1W' | '1M' | 'ALL'

function $(id) { return document.getElementById(id); }

function formatUsd(value) {
  const num = Number(value) || 0;
  const abs = Math.abs(num);
  let formatted;
  if (abs >= 1000) {
    formatted = abs.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  } else if (abs >= 1) {
    formatted = abs.toFixed(2);
  } else {
    formatted = abs.toFixed(4);
  }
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
  return '';
}

function createStars() {
  const container = $('stars');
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

function resampleEquity(history, rangeKey = 'ALL') {
  const points = (history || []).slice(-5000).map(p => ({ at: Number(p.at || 0), equity: Number(p.equity || 0) }));
  if (!points.length) return [];
  if (rangeKey === 'ALL') return points;
  const win = TF_RANGES[rangeKey];
  if (!win || win === Infinity || win <= 0) return points;
  const out = [];
  let bucket = null;
  for (const p of points) {
    const ts = Math.floor(p.at / win) * win;
    if (!bucket || bucket.ts !== ts) {
      if (bucket) out.push(bucket);
      bucket = { ts, at: ts, open: p.equity, high: p.equity, low: p.equity, close: p.equity, equity: p.equity };
    } else {
      bucket.high = Math.max(bucket.high, p.equity);
      bucket.low = Math.min(bucket.low, p.equity);
      bucket.close = p.equity;
      bucket.equity = p.equity;
    }
  }
  if (bucket) out.push(bucket);
  return out;
}

let _dailyPnlDisplay = null;
let _dailyPnlAnim = null;

function setMetricCard(elId, tag, valueText, valueClass = '') {
  const el = $(elId);
  if (!el) return;
  el.innerHTML = `<div class="metric-row"><span class="metric-tag">${tag}</span><span class="metric-number ${valueClass}">${valueText}</span></div>`;
}

function slideDailyPnl(target) {
  const next = Number(target) || 0;
  if (_dailyPnlDisplay === null || !Number.isFinite(_dailyPnlDisplay)) {
    _dailyPnlDisplay = next;
    setMetricCard('dailyPnlCard', 'USDT', formatUsd(next), pnlClass(next));
    return;
  }
  if (Math.abs(next - _dailyPnlDisplay) < 1e-9) {
    setMetricCard('dailyPnlCard', 'USDT', formatUsd(next), pnlClass(next));
    return;
  }
  if (_dailyPnlAnim) cancelAnimationFrame(_dailyPnlAnim);
  const from = _dailyPnlDisplay;
  const start = performance.now();
  const dur = Math.min(REFRESH_MS, 420);
  const step = (now) => {
    const t = Math.min(1, (now - start) / dur);
    const eased = 1 - Math.pow(1 - t, 3);
    const cur = from + (next - from) * eased;
    _dailyPnlDisplay = cur;
    setMetricCard('dailyPnlCard', 'USDT', formatUsd(cur), pnlClass(cur));
    if (t < 1) {
      _dailyPnlAnim = requestAnimationFrame(step);
    } else {
      _dailyPnlDisplay = next;
      _dailyPnlAnim = null;
      setMetricCard('dailyPnlCard', 'USDT', formatUsd(next), pnlClass(next));
    }
  };
  _dailyPnlAnim = requestAnimationFrame(step);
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
  const equity = account?.total_equity || 0;
  const available = account?.available_balance || 0;
  const margin = account?.total_margin || 0;
  const dailyPnl = Number(lastData?.sliding_pnl ?? 0) || 0;
  const unrealized = Number(lastData?.unrealized_pnl ?? 0) || 0;

  setMetricCard('accountValueCard', 'USDT', formatUsd(equity));
  setMetricCard('accountBalanceCard', 'USDT', formatUsd(available));
  setMetricCard('exposureCard', 'USDT', formatUsd(margin));
  slideDailyPnl(dailyPnl);
  slideUnrealized(unrealized);
  const tradesToday = lastData?.agent_state?.trades_today ?? 0;
  const hourlyTp = lastData?.agent_state?.hourly_tp_hits ?? 0;
  setMetricCard('tradesTodayCard', '#', String(tradesToday));
  setMetricCard('hourlyTpHitsCard', 'TP', String(hourlyTp), hourlyTp >= 3 ? 'positive' : '');
}

function renderOpenPositions(positions) {
  const tbody = $('openPositionsBody');
  if (!positions || !positions.length) {
    tbody.innerHTML = '<tr><td colspan="8" class="empty-cell">No open positions</td></tr>';
    return;
  }
  const rows = positions.map(pos => {
    const pnlClass_val = pnlClass(pos.unrealized_pnl);
    return `<tr>
      <td class="font-mono">${pos.symbol||'UNKNOWN'}</td>
      <td><span class="side-pill ${pos.side==='long'?'side-long':'side-short'}">${pos.side||'?'}</span></td>
      <td>${pos.size||0}</td>
      <td>${(pos.entry_price||0).toFixed(4)}</td>
      <td>${(pos.mark_price||0).toFixed(4)}</td>
      <td class="${pnlClass_val}">${formatUsd(pos.unrealized_pnl)}</td>
      <td>${pos.leverage||1}x</td>
      <td>${(pos.liquidation_price||0).toFixed(4)}</td>
    </tr>`;
  });
  tbody.innerHTML = rows.join('');
}

function renderClosedTrades(trades) {
  const tbody = $('closedTradesBody');
  if (!trades || !trades.length) {
    tbody.innerHTML = '<tr><td colspan="8" class="empty-cell">No closed trades in 48h</td></tr>';
    return;
  }
  const rows = trades.map(t => {
    const time = new Date(t.closedAt || t.closed_at || Date.now()).toLocaleTimeString();
    const cls = pnlClass(t.pnlUsd || 0);
    return `<tr>
      <td class="font-mono">${t.contract||'UNKNOWN'}</td>
      <td><span class="side-pill ${t.side==='long'?'side-long':'side-short'}">${t.side}</span></td>
      <td>${(t.entryPrice||0).toFixed(4)}</td>
      <td>${(t.exitPrice||0).toFixed(4)}</td>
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
  if (!entries || !entries.length) {
    container.innerHTML = '<div class="empty-state">No recent activity</div>';
    return;
  }
  const items = entries.slice(0, 30).map(e => {
    const time = new Date(e.loggedAt || Date.now()).toLocaleTimeString();
    const icon = e.type === 'system' ? '⚙️' : e.type === 'exec' ? '🔨' : e.type === 'decision' ? '🧠' : e.type === 'tp' ? '✅' : e.type === 'sl' ? '🛑' : '📋';
    return `<div class="activity-item">
      <span class="activity-time">${time}</span>
      <span class="activity-icon">${icon}</span>
      <span class="activity-msg">${e.message || ''}</span>
      ${e.execPnl !== undefined && e.execPnl !== null ? `<span class="activity-pnl ${pnlClass(e.execPnl)}">${formatUsd(e.execPnl)}</span>` : ''}
    </div>`;
  });
  container.innerHTML = items.join('');
}

function renderSyncInsights(insights) {
  const container = $('syncInsightList');
  if (!insights || !insights.length) {
    container.innerHTML = '';
    return;
  }
  container.innerHTML = insights.map(i => `<span class="sync-chip ${i.class||'info'}">${i.text}</span>`).join(' ');
}

function renderLivePill(agentRunning) {
  if (agentRunning) {
    $('livePill').textContent = 'LIVE';
    $('livePill').className = 'live-pill';
  } else {
    $('livePill').textContent = 'OFFLINE';
    $('livePill').className = 'live-pill offline';
  }
}

function renderSecondaryMeta(state) {
  const meta = $('metaLineSecondary');
  const agent = state?.agent_state || {};
  const parts = [];
  if (agent.is_running) {
    parts.push(`Trading: <span class="meta-tag positive">Active</span>`);
  } else {
    parts.push(`Trading: <span class="meta-tag warning">Paused</span>`);
  }
  const feed = state?.meta?.data_feed || 'live';
  parts.push(`Feed: <span class="meta-tag positive">${feed === 'live' ? 'Live market' : feed}</span>`);
  if (agent.account_connected) {
    parts.push(`API: <span class="meta-tag positive">Connected</span>`);
  } else {
    parts.push(`API: <span class="meta-tag warning">Syncing</span>`);
  }
  const startEq = agent.starting_equity || state?.meta?.starting_equity || 40;
  const universe = agent.universe_size || state?.meta?.universe_size || 0;
  parts.push(`Equity: <span class="meta-tag positive">$${Number(startEq).toFixed(0)} USDT</span>`);
  if (universe) {
    parts.push(`Universe: <span class="meta-tag positive">${universe}</span>`);
  }
  meta.innerHTML = parts.join(' | ');
}

function renderMetaSync(state) {
  const meta = $('metaLineSync');
  const agent = state?.agent_state || {};
  meta.textContent = `Status: ${agent.is_running ? 'Running' : 'Stopped'} | Account: ${agent.account_connected ? 'Connected' : 'Not connected'} | Positions: ${agent.positions_count || 0} | Range: ${chartRange}`;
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

    $('metaLinePrimary').textContent = `Exchange: BloFin | Live market data | Full USDT universe`;
    renderLivePill(agentState.is_running || false);
    renderSecondaryMeta(data);
    renderMetaSync(data);

    renderEquityChart(data?.equity_history || [], chartRange);
  } catch (err) {
    console.error('Dashboard render error:', err);
  } finally {
    document.body.classList.remove('is-startup-loading');
  }
}

function renderEquityChart(history, rangeKey = 'ALL') {
  const canvas = $('equityChartCanvas');
  if (!canvas) return;
  const points = resampleEquity(history || [], rangeKey);
  if (!points || points.length < 2) return;

  const ctx = canvas.getContext('2d');
  const rect = canvas.parentElement.getBoundingClientRect();
  canvas.width = rect.width || 900;
  canvas.height = 228;
  const w = canvas.width;
  const h = canvas.height;
  const padding = { top: 10, right: 20, bottom: 20, left: 60 };
  const chartW = w - padding.left - padding.right;
  const chartH = h - padding.top - padding.bottom;

  ctx.clearRect(0, 0, w, h);

  const equities = points.map(p => Number(p.equity || p.close || 0));
  const min = Math.min(...equities) * 0.999;
  const max = Math.max(...equities) * 1.001;
  const range = max - min || 1;

  ctx.strokeStyle = '#1e2633';
  ctx.lineWidth = 1;
  for (let i = 0; i < 5; i++) {
    const y = padding.top + (chartH / 4) * i;
    ctx.beginPath();
    ctx.moveTo(padding.left, y);
    ctx.lineTo(padding.right + chartW, y);
    ctx.stroke();
  }

  ctx.beginPath();
  ctx.strokeStyle = '#00d084';
  ctx.lineWidth = 2;
  ctx.lineJoin = 'round';
  points.forEach((p, i) => {
    const x = padding.left + (i / Math.max(points.length - 1, 1)) * chartW;
    const v = p.equity !== undefined ? p.equity : (p.close || 0);
    const y = padding.top + chartH - ((v - min) / range) * chartH;
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();

  const lastX = padding.left + chartW;
  const baseY = padding.top + chartH;
  ctx.lineTo(lastX, baseY);
  ctx.lineTo(padding.left, baseY);
  ctx.closePath();
  const gradient = ctx.createLinearGradient(0, padding.top, 0, baseY);
  gradient.addColorStop(0, 'rgba(0, 208, 132, 0.25)');
  gradient.addColorStop(1, 'rgba(0, 208, 132, 0.0)');
  ctx.fillStyle = gradient;
  ctx.fill();

  ctx.fillStyle = '#9aa4b2';
  ctx.font = '10px system-ui';
  ctx.textAlign = 'right';
  for (let i = 0; i <= 4; i++) {
    const val = min + (range / 4) * (4 - i);
    const y = padding.top + (chartH / 4) * i;
    ctx.fillText('$' + val.toFixed(2), padding.left - 5, y + 3);
  }

  const current = equities[equities.length - 1];
  $('equityChartValue').textContent = formatUsd(current);
  const first = equities[0];
  const delta = current - first;
  const pct = first > 0 ? (delta / first) * 100 : 0;
  $('equityChartChange').textContent = `${delta >= 0 ? '+' : ''}${formatUsd(delta)} (${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%)`;
  $('equityChartChange').className = `growth-change ${pct >= 0 ? 'positive' : 'negative'}`;
  const label = rangeKey === 'ALL' ? `${points.length.toLocaleString()} snapshots` : `${points.length.toLocaleString()} ${rangeKey} buckets`;
  $('equityChartRange').textContent = `${label}, min $${min.toFixed(2)} — max $${max.toFixed(2)}`;
}

function setChartRange(rangeKey) {
  if (!TF_RANGES[rangeKey]) return;
  chartRange = rangeKey;
  document.querySelectorAll('.timeframe-chip').forEach(btn => {
    btn.classList.toggle('active', String(btn.dataset.range || '') === rangeKey);
  });
  if (lastData?.equity_history?.length) {
    renderEquityChart(lastData.equity_history, chartRange);
  }
  const meta = $('metaLineSync');
  const agentState = lastData?.agent_state || {};
  if (meta) {
    meta.textContent = `Status: ${agentState.is_running ? 'Running' : 'Stopped'} | Account: ${agentState.account_connected ? 'Connected' : 'Not connected'} | Positions: ${agentState.positions_count || 0} | Range: ${chartRange}`;
  }
}

async function connectWS() {
  try {
    ws = new WebSocket(WS_URL);
    ws.onopen = () => {
      reconnectAttempts = 0;
      $('livePill').textContent = 'SYNCING';
      $('livePill').className = 'live-pill syncing';
    };
    ws.onmessage = (evt) => {
      const msg = JSON.parse(evt.data);
      if (msg.type === 'state_update' || msg.type === 'init') {
        updateDashboard(msg.data);
      }
    };
    ws.onerror = () => {};
    ws.onclose = () => {
      $('livePill').textContent = 'RECONNECTING';
      $('livePill').className = 'live-pill syncing';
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

function initControls() {
  $('resetDashboardLayoutBtn').addEventListener('click', () => {
    const toast = $('layoutToast');
    toast.textContent = 'Layout reset';
    setTimeout(() => toast.textContent = '', 2000);
  });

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
    chartCloseBtn.addEventListener('click', () => {
      chartOverlay.style.display = 'none';
    });
  }
}

document.addEventListener('DOMContentLoaded', () => {
  createStars();
  initControls();

  setInterval(pollREST, REFRESH_MS);
  pollREST();
  try {
    connectWS();
  } catch (e) {
    console.warn('WebSocket init failed; REST polling active', e);
  }

  window.addEventListener('resize', () => {
    if (lastData?.equity_history?.length) {
      renderEquityChart(lastData.equity_history, chartRange);
    }
  });
});
