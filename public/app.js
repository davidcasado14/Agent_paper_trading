const eur = new Intl.NumberFormat('es-ES', { style: 'currency', currency: 'EUR' });
const num = new Intl.NumberFormat('es-ES', { maximumFractionDigits: 4 });
const pct = new Intl.NumberFormat('es-ES', { maximumFractionDigits: 1, minimumFractionDigits: 1 });

let lastState = null;
let selectedAgent = localStorage.getItem('selectedAgent') || 'conservative';

function money(value) {
  return eur.format(Number(value || 0));
}

function signedMoney(value) {
  const n = Number(value || 0);
  return `${n >= 0 ? '+' : ''}${money(n)}`;
}

function signedPct(value) {
  const n = Number(value || 0);
  return `${n >= 0 ? '+' : ''}${pct.format(n)}%`;
}

function cls(value) {
  const n = Number(value || 0);
  if (n > 0.0001) return 'good';
  if (n < -0.0001) return 'bad';
  return 'muted';
}

async function api(path, options = {}) {
  const cloud = window.PAPER_TRADING_CONFIG;
  if (cloud?.enabled && path.startsWith('/api/state')) {
    const params = new URLSearchParams(path.split('?')[1] || '');
    const agent = params.get('agent') || selectedAgent;
    const query = new URLSearchParams({ id: 'eq.paper_trading', select: 'state' });
    const res = await fetch(`${cloud.supabaseUrl.replace(/\/$/, '')}/rest/v1/paper_trading_state?${query}`, {
      headers: {
        apikey: cloud.supabaseAnonKey,
        Authorization: `Bearer ${cloud.supabaseAnonKey}`,
      },
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const rows = await res.json();
    const state = rows[0]?.state?.dashboards?.[agent];
    if (!state) throw new Error('Todavia no hay estado cloud guardado');
    return state;
  }
  const res = await fetch(path, options);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

function renderState(state) {
  lastState = state;
  selectedAgent = state.selected_agent_id || selectedAgent;
  localStorage.setItem('selectedAgent', selectedAgent);
  renderAgentControls(state);
  const selectedMeta = (state.agents || []).find(a => a.agent_id === selectedAgent);
  const strategyLabel = selectedMeta?.mode === 'short_term' ? 'short term tecnico' : 'fundamental S5/S6';
  document.getElementById('strategyPill').textContent = strategyLabel;
  document.getElementById('statusLine').textContent = `Ultima actualizacion ${new Date(state.ts).toLocaleString('es-ES')} | ${selectedMeta?.name || 'Agente'} ${state.config.agent_enabled ? 'activo' : 'pausado'} | Intervalo ${state.config.poll_interval_seconds}s`;
  document.getElementById('toggleAgent').textContent = state.config.agent_enabled ? 'Pausar agente' : 'Activar agente';
  const cloudMode = Boolean(window.PAPER_TRADING_CONFIG?.enabled);
  document.getElementById('runNow').hidden = cloudMode;
  document.getElementById('toggleAgent').hidden = cloudMode;
  document.getElementById('resetAccount').hidden = cloudMode;
  document.getElementById('cash').textContent = money(state.summary.cash_eur);
  document.getElementById('positionsValue').textContent = money(state.summary.positions_value_eur);
  document.getElementById('totalEquity').textContent = money(state.summary.total_equity_eur);
  const pnl = document.getElementById('totalPnl');
  pnl.textContent = `${signedMoney(state.summary.total_pnl_eur)} (${signedPct(state.summary.total_pnl_pct)})`;
  pnl.className = cls(state.summary.total_pnl_eur);

  document.getElementById('positionsCount').textContent = state.positions.length;
  document.getElementById('watchCount').textContent = state.prices.length;

  const targetsBySymbol = {};
  (state.decisions || []).forEach(decision => {
    if (decision.target_eur !== null && decision.target_eur !== undefined && !targetsBySymbol[decision.symbol]) {
      targetsBySymbol[decision.symbol] = decision;
    }
  });
  const positionsBody = document.getElementById('positionsBody');
  positionsBody.innerHTML = state.positions.length ? state.positions.map(p => `
    <tr>
      <td><strong>${p.symbol}</strong><br><span class="muted">${p.currency}</span></td>
      <td>${num.format(p.quantity)}</td>
      <td>${money(p.current_price_eur)}<br><span class="muted">coste ${money(p.avg_cost_eur)} · ${p.price_ts ? new Date(p.price_ts).toLocaleTimeString('es-ES') : 'sin precio'}</span></td>
      <td>${(p.target_price_eur ?? targetsBySymbol[p.symbol]?.target_eur) !== null && (p.target_price_eur ?? targetsBySymbol[p.symbol]?.target_eur) !== undefined ? `${money(p.target_price_eur ?? targetsBySymbol[p.symbol].target_eur)}<br><span class="muted">${signedPct(p.target_upside_pct ?? targetsBySymbol[p.symbol]?.upside_pct)}</span>` : '<span class="muted">N/D</span>'}</td>
      <td>${money(p.market_value_eur)}</td>
      <td class="${cls(p.unrealized_pnl_eur)}">${signedMoney(p.unrealized_pnl_eur)}<br>${signedPct(p.unrealized_pnl_pct)}</td>
    </tr>
  `).join('') : '<tr><td colspan="6" class="muted">Sin posiciones abiertas todavia.</td></tr>';

  const pricesBody = document.getElementById('pricesBody');
  pricesBody.innerHTML = state.prices.map(p => `
    <tr>
      <td><strong>${p.symbol}</strong><br><span class="muted">${new Date(p.ts).toLocaleTimeString('es-ES')}</span></td>
      <td>${money(p.price_eur)}<br><span class="muted">${Number(p.price_native).toFixed(2)} ${p.currency}</span></td>
      <td>${p.currency}</td>
      <td class="${cls(p.change_pct)}">${p.change_pct === null ? '-' : signedPct(p.change_pct)}</td>
      <td><span class="muted">${p.source}</span></td>
    </tr>
  `).join('') || '<tr><td colspan="5" class="muted">Pulsa Ejecutar ahora para cargar precios.</td></tr>';

  const decisionList = document.getElementById('decisionList');
  decisionList.innerHTML = state.decisions.slice(0, 16).map(d => `
    <article class="decision">
      <div><strong>${d.symbol}</strong><br><span class="muted">${new Date(d.ts).toLocaleTimeString('es-ES')}</span></div>
      <div><span class="badge ${d.action}">${d.action}</span></div>
      <div><strong>${Number(d.score).toFixed(1)}</strong><br><span class="muted">conf. ${Number(d.confidence).toFixed(0)}%</span></div>
      <p>${d.rationale}</p>
    </article>
  `).join('') || '<article class="decision"><p class="muted">Todavia no hay decisiones. Pulsa Ejecutar ahora.</p></article>';

  const tradesBody = document.getElementById('tradesBody');
  tradesBody.innerHTML = state.trades.slice(0, 30).map(t => `
    <tr>
      <td>${new Date(t.ts).toLocaleString('es-ES')}</td>
      <td><strong>${t.symbol}</strong><br><span class="muted">${num.format(t.quantity)}</span></td>
      <td><span class="badge ${t.side === 'BUY' ? 'BUY' : 'SELL'}">${t.side}</span></td>
      <td>${money(t.gross_value_eur)}</td>
      <td class="${cls(t.realized_pnl_eur)}">${signedMoney(t.realized_pnl_eur)}</td>
    </tr>
  `).join('') || '<tr><td colspan="5" class="muted">Sin operaciones ejecutadas.</td></tr>';

  drawChart(state.snapshots || []);
}

function renderAgentControls(state) {
  const select = document.getElementById('agentSelect');
  const previous = select.value || selectedAgent;
  select.innerHTML = (state.agents || []).map(agent => `
    <option value="${agent.agent_id}">${agent.name}</option>
  `).join('');
  select.value = (state.agents || []).some(a => a.agent_id === previous) ? previous : selectedAgent;

  const compare = document.getElementById('agentCompare');
  compare.innerHTML = (state.compare || []).map(agent => `
    <article class="agentCard ${agent.agent_id === selectedAgent ? 'active' : ''}" data-agent="${agent.agent_id}">
      <div class="agentCardTop">
        <h3>${agent.name}</h3>
        <span class="pill">${agent.mode === 'short_term' ? 'alto riesgo' : 'conservador'}</span>
      </div>
      <div class="agentCardGrid">
        <div><span>Equity</span><strong>${money(agent.total_equity_eur)}</strong></div>
        <div><span>P/L</span><strong class="${cls(agent.total_pnl_eur)}">${signedMoney(agent.total_pnl_eur)}</strong></div>
        <div><span>Cash</span><strong>${money(agent.cash_eur)}</strong></div>
      </div>
    </article>
  `).join('');
  compare.querySelectorAll('.agentCard').forEach(card => {
    card.addEventListener('click', () => {
      selectedAgent = card.dataset.agent;
      localStorage.setItem('selectedAgent', selectedAgent);
      refresh();
    });
  });
}

function drawChart(points) {
  const canvas = document.getElementById('equityChart');
  const ctx = canvas.getContext('2d');
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, w, h);
  ctx.strokeStyle = '#dce3e7';
  ctx.lineWidth = 1;
  for (let i = 0; i < 5; i++) {
    const y = 20 + i * ((h - 40) / 4);
    ctx.beginPath(); ctx.moveTo(40, y); ctx.lineTo(w - 20, y); ctx.stroke();
  }
  if (points.length < 2) {
    ctx.fillStyle = '#66737b';
    ctx.font = '14px system-ui';
    ctx.fillText('La curva aparecera cuando haya varios snapshots.', 44, h / 2);
    return;
  }
  const values = points.map(p => Number(p.total_equity_eur));
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = Math.max(1, max - min);
  ctx.strokeStyle = '#166b60';
  ctx.lineWidth = 3;
  ctx.beginPath();
  points.forEach((p, i) => {
    const x = 42 + i * ((w - 68) / Math.max(1, points.length - 1));
    const y = h - 28 - ((Number(p.total_equity_eur) - min) / span) * (h - 56);
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.stroke();
  ctx.fillStyle = '#182024';
  ctx.font = '12px system-ui';
  ctx.fillText(money(max), 42, 18);
  ctx.fillText(money(min), 42, h - 10);
}

async function refresh() {
  try {
    renderState(await api(`/api/state?agent=${encodeURIComponent(selectedAgent)}`));
  } catch (err) {
    document.getElementById('statusLine').textContent = `Error cargando estado: ${err.message}`;
  }
}

async function runNow() {
  const btn = document.getElementById('runNow');
  btn.disabled = true;
  btn.textContent = 'Ejecutando...';
  try {
    const data = await api(`/api/tick?agent=${encodeURIComponent(selectedAgent)}`, { method: 'POST' });
    renderState(data.state);
  } finally {
    btn.disabled = false;
    btn.textContent = 'Ejecutar ahora';
  }
}

document.getElementById('runNow').addEventListener('click', runNow);
document.getElementById('agentSelect').addEventListener('change', event => {
  selectedAgent = event.target.value;
  localStorage.setItem('selectedAgent', selectedAgent);
  refresh();
});
document.getElementById('toggleAgent').addEventListener('click', async () => {
  await api(`/api/toggle-agent?agent=${encodeURIComponent(selectedAgent)}`, { method: 'POST' });
  refresh();
});
document.getElementById('resetAccount').addEventListener('click', async () => {
  if (!confirm('Resetear solo el agente seleccionado a su capital inicial?')) return;
  const data = await api(`/api/reset?agent=${encodeURIComponent(selectedAgent)}`, { method: 'POST' });
  renderState(data.state);
});

refresh();
setInterval(refresh, 10000);
