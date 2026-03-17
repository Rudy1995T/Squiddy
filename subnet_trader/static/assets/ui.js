const POLL_INTERVALS = {
  status: 15000,
  performance: 30000,
  positions: 30000,
  decisions: 60000,
  equity: 60000,
  fills: 60000,
};

const STALE_BADGES = {
  status: ["header-stale", "system-stale"],
  performance: ["kpi-stale"],
  positions: ["positions-stale"],
  decisions: ["decisions-stale"],
  equity: ["chart-stale"],
  fills: ["fills-stale"],
};

const state = {
  view: resolveView(),
  range: "30d",
  status: makeResourceState(),
  performance: makeResourceState(),
  positions: makeResourceState(),
  decisions: makeResourceState(),
  equity: makeResourceState(),
  fills: makeResourceState(),
  rebalancePending: false,
  exportError: null,
  exportFiles: null,
};

const dateTimeFormatter = new Intl.DateTimeFormat(undefined, {
  month: "short",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
});

const shortDateFormatter = new Intl.DateTimeFormat(undefined, {
  month: "short",
  day: "2-digit",
});

document.addEventListener("DOMContentLoaded", () => {
  wireControls();
  markActiveRoute();
  highlightCurrentView();
  renderStatus();
  renderKpis();
  renderChart();
  renderPositions();
  renderFills();
  renderDecisions();
  refreshAll();
  startPolling();
  window.setInterval(updateStaleBadges, 1000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      refreshAll();
    }
  });
});

function makeResourceState() {
  return {
    data: null,
    error: null,
    lastSuccessAt: 0,
  };
}

function resolveView() {
  const path = window.location.pathname.replace(/\/+$/, "");
  if (path.endsWith("/fills")) {
    return "fills";
  }
  if (path.endsWith("/decisions")) {
    return "decisions";
  }
  return "dashboard";
}

function wireControls() {
  $("refresh-all").addEventListener("click", () => refreshAll());
  $("run-rebalance-action").addEventListener("click", handleManualRebalance);
  $("pause-resume-action").addEventListener("click", handlePauseResume);
  $("export-data").addEventListener("click", handleExport);
  document.querySelectorAll("[data-range]").forEach((button) => {
    button.addEventListener("click", async () => {
      state.range = button.dataset.range || "30d";
      updateRangeButtons();
      await loadEquity();
    });
  });
}

function markActiveRoute() {
  const activeId =
    state.view === "fills"
      ? "nav-fills"
      : state.view === "decisions"
        ? "nav-decisions"
        : "nav-dashboard";
  ["nav-dashboard", "nav-fills", "nav-decisions"].forEach((id) => {
    $(id).classList.toggle("is-active", id === activeId);
  });
}

function highlightCurrentView() {
  const sectionId = state.view === "fills" ? "fills-section" : state.view === "decisions" ? "decisions-section" : null;
  if (!sectionId) {
    return;
  }
  const section = $(sectionId);
  section.classList.add("is-spotlight");
  window.setTimeout(() => {
    section.scrollIntoView({ behavior: "smooth", block: "start" });
  }, 120);
}

async function refreshAll() {
  await Promise.allSettled([
    loadStatus(),
    loadPerformance(),
    loadPositions(),
    loadDecisions(),
    loadEquity(),
    loadFills(),
  ]);
}

function startPolling() {
  schedule("status", loadStatus);
  schedule("performance", loadPerformance);
  schedule("positions", loadPositions);
  schedule("decisions", loadDecisions);
  schedule("equity", loadEquity);
  schedule("fills", loadFills);
}

function schedule(resource, loader) {
  window.setInterval(() => {
    updateStaleBadges();
    if (document.hidden) {
      return;
    }
    loader();
  }, POLL_INTERVALS[resource]);
}

async function loadStatus() {
  try {
    const data = await fetchJson("/status");
    setSuccess("status", data);
  } catch (error) {
    setError("status", error);
  }
  renderStatus();
  renderKpis();
}

async function loadPerformance() {
  try {
    const data = await fetchJson("/paper/performance");
    setSuccess("performance", data);
  } catch (error) {
    setError("performance", error);
  }
  renderKpis();
}

async function loadPositions() {
  try {
    const data = await fetchJson("/positions");
    setSuccess("positions", data);
  } catch (error) {
    setError("positions", error);
  }
  renderPositions();
}

async function loadDecisions() {
  const limit = state.view === "decisions" ? 100 : 12;
  try {
    const data = await fetchJson(`/decisions/recent?limit=${limit}`);
    setSuccess("decisions", data);
  } catch (error) {
    setError("decisions", error);
  }
  renderDecisions();
}

async function loadEquity() {
  try {
    const data = await fetchJson(`/paper/equity?range=${encodeURIComponent(state.range)}`);
    setSuccess("equity", data);
  } catch (error) {
    setError("equity", error);
  }
  renderChart();
  renderKpis();
}

async function loadFills() {
  const limit = state.view === "fills" ? 100 : 12;
  try {
    const data = await fetchJson(`/fills/recent?limit=${limit}`);
    setSuccess("fills", data);
  } catch (error) {
    setError("fills", error);
  }
  renderFills();
}

async function handleManualRebalance() {
  const status = state.status.data;
  if (!status || status.kill_switch_engaged || state.rebalancePending) {
    return;
  }
  const confirmation = status.paused
    ? "Bot is paused. Run a one-off rebalance anyway?"
    : "Run a one-off rebalance now?";
  if (!window.confirm(confirmation)) {
    return;
  }

  state.rebalancePending = true;
  renderStatus();
  try {
    const data = await fetchJson("/rebalance", { method: "POST" });
    setSuccess("status", data);
    renderStatus();
    await Promise.allSettled([loadPerformance(), loadPositions(), loadDecisions(), loadEquity(), loadFills()]);
  } catch (error) {
    setError("status", error);
    renderStatus();
  } finally {
    state.rebalancePending = false;
    renderStatus();
  }
}

async function handlePauseResume() {
  const status = state.status.data;
  if (!status || status.kill_switch_engaged) {
    return;
  }
  const action = status.paused ? "resume" : "pause";
  const confirmation = status.paused
    ? "Resume automated trading?"
    : "Pause automated trading?";
  if (!window.confirm(confirmation)) {
    return;
  }

  const button = $("pause-resume-action");
  button.disabled = true;
  try {
    const data = await fetchJson(`/${action}`, { method: "POST" });
    setSuccess("status", data);
    renderStatus();
    await Promise.allSettled([loadPerformance(), loadPositions(), loadDecisions(), loadFills()]);
  } catch (error) {
    setError("status", error);
    renderStatus();
  } finally {
    button.disabled = false;
  }
}

async function handleExport() {
  const button = $("export-data");
  button.disabled = true;
  state.exportError = null;
  try {
    const data = await fetchJson("/export");
    state.exportFiles = data.files || {};
  } catch (error) {
    state.exportError = describeError(error);
  } finally {
    button.disabled = false;
    renderExport();
  }
}

function renderStatus() {
  const status = state.status.data;
  renderError("status-error", state.status.error);
  if (!status) {
    return;
  }

  $("hero-copy").textContent = status.dry_run
    ? "Paper-trading workstation with live health, fills, and strategy audit visibility."
    : "Live-trading workstation with execution health, fills, and risk control visibility.";

  setBadge($("mode-badge"), status.dry_run ? "DRY RUN" : "LIVE", status.dry_run ? "badge-accent" : "badge-loss");
  setBadge($("pause-badge"), status.paused ? "PAUSED" : "RUNNING", status.paused ? "badge-loss" : "badge-gain");
  setBadge(
    $("kill-switch-badge"),
    status.kill_switch_engaged ? "KILL SWITCH ON" : "KILL SWITCH CLEAR",
    status.kill_switch_engaged ? "badge-loss" : "badge-neutral",
  );

  $("last-rebalance").textContent = formatDateTime(status.last_rebalance_at);
  $("last-exit-watch").textContent = formatDateTime(status.last_exit_watch_at);

  const rebalanceBusy = Boolean(status.rebalance_in_progress) || state.rebalancePending;
  const rebalanceButton = $("run-rebalance-action");
  rebalanceButton.disabled = Boolean(status.kill_switch_engaged) || rebalanceBusy;
  rebalanceButton.textContent = status.kill_switch_engaged
    ? "Kill switch engaged"
    : rebalanceBusy
      ? "Running rebalance..."
      : "Rebalance now";

  const pauseResumeButton = $("pause-resume-action");
  pauseResumeButton.disabled = Boolean(status.kill_switch_engaged);
  pauseResumeButton.textContent = status.kill_switch_engaged
    ? "Kill switch engaged"
    : status.paused
      ? "Resume bot"
      : "Pause bot";

  $("status-mode").textContent = status.dry_run ? "Dry run ledger active" : "Live execution enabled";
  applyTone($("status-degraded"), status.degraded_mode ? "Degraded mode active" : "Nominal", status.degraded_mode ? "value-negative" : "value-positive");
  $("status-last-error").textContent = status.last_error || "None reported";
  const deployedTao = Number(status.deployed_tao ?? ((Number(status.total_equity_tao) || 0) - (Number(status.cash_tao) || 0)));
  $("status-unstaked").textContent = formatTao(status.cash_tao);
  $("status-deployed").textContent = formatTao(deployedTao);
  $("status-total-equity").textContent = formatTao(status.total_equity_tao);

  renderRpcList(status.rpc_endpoints || []);
  updateStaleBadges();
}

function renderRpcList(items) {
  const list = $("rpc-list");
  if (!items.length) {
    list.innerHTML = '<div class="rpc-item"><div class="rpc-meta">No RPC health snapshots yet.</div></div>';
    return;
  }
  list.innerHTML = items
    .map((item) => {
      const badgeClass = item.healthy ? "badge-gain" : "badge-loss";
      const errorText = item.last_error ? `<div class="rpc-meta">${escapeHtml(item.last_error)}</div>` : "";
      return `
        <article class="rpc-item">
          <div class="rpc-item-head">
            <span class="badge ${badgeClass}">${item.healthy ? "Healthy" : "Unhealthy"}</span>
            <span class="value-chip">Failures ${escapeHtml(String(item.failures ?? 0))}</span>
          </div>
          <div class="rpc-endpoint">${escapeHtml(item.endpoint || "Unknown endpoint")}</div>
          <div class="rpc-meta">Last checked ${escapeHtml(formatDateTime(item.last_checked_at))}</div>
          ${errorText}
        </article>
      `;
    })
    .join("");
}

function renderKpis() {
  const performance = state.performance.data;
  const status = state.status.data;
  const equityPoints = state.equity.data?.points || [];
  const paperAvailable = Boolean(performance?.available);
  const chartDrawdown = equityPoints.length ? Math.max(...equityPoints.map((point) => Number(point.drawdown_pct) || 0)) : null;

  renderError("kpi-error", state.performance.error || (!status ? state.status.error : null));

  const currentUnstakedTao = paperAvailable ? Number(performance.cash_tao) || 0 : Number(status?.cash_tao) || 0;
  const currentDeployedTao = paperAvailable
    ? Number(performance.deployed_tao ?? ((Number(performance.current_equity_tao) || 0) - currentUnstakedTao)) || 0
    : Number(status?.deployed_tao ?? ((Number(status?.total_equity_tao) || 0) - currentUnstakedTao)) || 0;

  setMetric(
    "current-equity",
    formatTao(paperAvailable ? performance.current_equity_tao : status?.total_equity_tao),
    paperAvailable
      ? `Unstaked ${formatTao(currentUnstakedTao)} | Deployed ${formatTao(currentDeployedTao)} from ${formatTao(performance.initial_cash_tao)} start`
      : status
        ? `Unstaked ${formatTao(currentUnstakedTao)} | Deployed ${formatTao(currentDeployedTao)}`
        : "Waiting for ledger snapshots",
    "value-neutral",
  );

  if (paperAvailable) {
    const totalReturnTao = signedDisplay(performance.total_return_tao, " TAO", 2);
    const totalReturnPct = signedDisplay(performance.total_return_pct, "%", 2);
    const realizedPnl = signedDisplay(performance.realized_pnl_tao, " TAO", 2);
    const unrealizedPnl = signedDisplay(performance.unrealized_pnl_tao, " TAO", 2);
    const maxDrawdown = inverseDisplay(performance.max_drawdown_pct, "%", 2);

    setMetric("total-return-tao", totalReturnTao.text, `Peak ${formatTao(performance.equity_peak_tao)}`, totalReturnTao.className);
    setMetric("total-return-pct", totalReturnPct.text, `${performance.trade_count || 0} total fills`, totalReturnPct.className);
    setMetric("realized-pnl", realizedPnl.text, `${performance.winning_sells || 0} wins / ${performance.losing_sells || 0} losses`, realizedPnl.className);
    setMetric("unrealized-pnl", unrealizedPnl.text, `${performance.open_positions || 0} open holdings`, unrealizedPnl.className);
    setMetric("win-rate", `${formatNumber(performance.win_rate_pct, 2)}%`, `${performance.sell_count || 0} completed sells`, "value-neutral");
    setMetric("max-drawdown", maxDrawdown.text, `Equity peak ${formatTao(performance.equity_peak_tao)}`, maxDrawdown.className);
    setMetric("open-positions", String(performance.open_positions || 0), `${performance.recent_fills?.length || 0} recent fills cached`, "value-neutral");
    return;
  }

  const chartDrawdownText = chartDrawdown == null ? "--" : `${formatNumber(chartDrawdown, 2)}%`;
  setMetric("total-return-tao", "--", "Paper-only metric in live mode", "value-neutral");
  setMetric("total-return-pct", "--", status?.dry_run ? "Waiting for paper performance" : "Paper-only metric in live mode", "value-neutral");
  setMetric("realized-pnl", "--", status?.dry_run ? "Waiting for sells" : "Paper-only metric in live mode", "value-neutral");
  setMetric("unrealized-pnl", "--", status?.dry_run ? "Waiting for positions" : "Paper-only metric in live mode", "value-neutral");
  setMetric("win-rate", "--", status?.dry_run ? "Waiting for sells" : "Paper-only metric in live mode", "value-neutral");
  setMetric("max-drawdown", chartDrawdownText, chartDrawdown == null ? "Waiting for metrics" : "Derived from equity history", chartDrawdown == null ? "value-neutral" : "value-negative");
  setMetric("open-positions", status ? String(status.positions || 0) : "--", status ? `${status.dry_run ? "Dry-run" : "Live"} holdings` : "Waiting for data", "value-neutral");
}

function setMetric(key, valueText, metaText, toneClass) {
  const valueNode = $(`kpi-${key}`);
  const metaNode = $(`kpi-${key}-meta`);
  applyTone(valueNode, valueText, toneClass);
  metaNode.textContent = metaText;
}

function renderChart() {
  const chart = $("equity-chart");
  const points = state.equity.data?.points || [];
  renderError("chart-error", state.equity.error);
  updateRangeButtons();

  if (!state.equity.data && !state.equity.error) {
    chart.innerHTML = '<div class="chart-placeholder shimmer-block"></div>';
    $("chart-summary").textContent = "Loading equity history.";
    return;
  }

  if (!points.length) {
    chart.innerHTML = `
      <div class="chart-empty">
        <div>
          <strong>No paper trades recorded yet</strong>
          <span>Bot is collecting signals and waiting for valid entries.</span>
        </div>
      </div>
    `;
    $("chart-summary").textContent = "The equity curve will populate once the ledger records metrics snapshots.";
    return;
  }

  chart.innerHTML = buildChartSvg(points);
  $("chart-summary").textContent = buildChartSummary(points);
}

function buildChartSvg(points) {
  const width = 960;
  const height = 360;
  const left = 56;
  const right = 22;
  const top = 18;
  const equityHeight = 210;
  const gap = 28;
  const drawdownHeight = 72;
  const chartWidth = width - left - right;
  const plotBottom = top + equityHeight;
  const drawdownTop = plotBottom + gap;
  const drawdownBottom = drawdownTop + drawdownHeight;
  const equities = points.map((point) => Number(point.equity_tao) || 0);
  const drawdowns = points.map((point) => Number(point.drawdown_pct) || 0);
  let minEquity = Math.min(...equities);
  let maxEquity = Math.max(...equities);
  if (minEquity === maxEquity) {
    minEquity -= 1;
    maxEquity += 1;
  }
  const maxDrawdown = Math.max(...drawdowns, 1);
  const xForIndex = (index) => left + (chartWidth * index) / Math.max(points.length - 1, 1);
  const yForEquity = (value) => top + (1 - (value - minEquity) / (maxEquity - minEquity)) * equityHeight;
  const yForDrawdown = (value) => drawdownTop + (value / maxDrawdown) * drawdownHeight;
  const linePath = points
    .map((point, index) => `${index === 0 ? "M" : "L"} ${xForIndex(index).toFixed(2)} ${yForEquity(Number(point.equity_tao) || 0).toFixed(2)}`)
    .join(" ");
  const areaPath = `${linePath} L ${xForIndex(points.length - 1).toFixed(2)} ${plotBottom.toFixed(2)} L ${xForIndex(0).toFixed(2)} ${plotBottom.toFixed(2)} Z`;
  const drawdownPath = points
    .map((point, index) => `${index === 0 ? "M" : "L"} ${xForIndex(index).toFixed(2)} ${yForDrawdown(Number(point.drawdown_pct) || 0).toFixed(2)}`)
    .join(" ");
  const drawdownArea = `${drawdownPath} L ${xForIndex(points.length - 1).toFixed(2)} ${drawdownTop.toFixed(2)} L ${xForIndex(0).toFixed(2)} ${drawdownTop.toFixed(2)} Z`;
  const gridLines = Array.from({ length: 5 }, (_, index) => {
    const y = top + (equityHeight / 4) * index;
    const value = maxEquity - ((maxEquity - minEquity) / 4) * index;
    return `
      <line x1="${left}" y1="${y.toFixed(2)}" x2="${width - right}" y2="${y.toFixed(2)}" stroke="rgba(255,255,255,0.08)" stroke-dasharray="3 5" />
      <text x="${left - 12}" y="${(y + 4).toFixed(2)}" text-anchor="end">${escapeHtml(formatNumber(value, 2))}</text>
    `;
  }).join("");
  const xLabels = [0, Math.floor((points.length - 1) / 2), points.length - 1]
    .filter((value, index, array) => array.indexOf(value) === index)
    .map((index) => {
      const x = xForIndex(index);
      return `<text x="${x.toFixed(2)}" y="${(height - 12).toFixed(2)}" text-anchor="middle">${escapeHtml(shortDateFormatter.format(new Date(points[index].timestamp)))}</text>`;
    })
    .join("");
  const killSwitchMarkers = points
    .map((point, index) => {
      if (!point.kill_switch) {
        return "";
      }
      return `<circle cx="${xForIndex(index).toFixed(2)}" cy="${yForEquity(Number(point.equity_tao) || 0).toFixed(2)}" r="4" fill="#ff7b72" />`;
    })
    .join("");

  return `
    <svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Equity curve and drawdown chart">
      <defs>
        <linearGradient id="equity-fill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="rgba(108, 182, 255, 0.40)" />
          <stop offset="100%" stop-color="rgba(108, 182, 255, 0.02)" />
        </linearGradient>
        <linearGradient id="drawdown-fill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="rgba(255, 123, 114, 0.32)" />
          <stop offset="100%" stop-color="rgba(255, 123, 114, 0.04)" />
        </linearGradient>
      </defs>
      <text x="${left}" y="${top - 4}" fill="#c3a15c">Equity</text>
      <text x="${left}" y="${drawdownTop - 8}" fill="#ff7b72">Drawdown %</text>
      ${gridLines}
      <line x1="${left}" y1="${drawdownTop}" x2="${width - right}" y2="${drawdownTop}" stroke="rgba(255,255,255,0.08)" />
      <path d="${areaPath}" fill="url(#equity-fill)" />
      <path d="${linePath}" fill="none" stroke="#6cb6ff" stroke-width="3" stroke-linejoin="round" stroke-linecap="round" />
      <path d="${drawdownArea}" fill="url(#drawdown-fill)" />
      <path d="${drawdownPath}" fill="none" stroke="#ff7b72" stroke-width="2" stroke-dasharray="5 5" stroke-linejoin="round" stroke-linecap="round" />
      ${killSwitchMarkers}
      <text x="${left - 12}" y="${(drawdownTop + 4).toFixed(2)}" text-anchor="end">0.00</text>
      <text x="${left - 12}" y="${(drawdownBottom + 4).toFixed(2)}" text-anchor="end">${escapeHtml(formatNumber(maxDrawdown, 2))}</text>
      ${xLabels}
    </svg>
  `;
}

function buildChartSummary(points) {
  const first = points[0];
  const last = points[points.length - 1];
  const delta = (Number(last.equity_tao) || 0) - (Number(first.equity_tao) || 0);
  const maxDrawdown = Math.max(...points.map((point) => Number(point.drawdown_pct) || 0), 0);
  const killSwitchHits = points.filter((point) => point.kill_switch).length;
  const direction = delta > 0 ? "up" : delta < 0 ? "down" : "flat";
  const killSwitchText = killSwitchHits ? ` Kill switch flagged ${killSwitchHits} snapshot${killSwitchHits === 1 ? "" : "s"}.` : "";
  return `Range ${state.range.toUpperCase()} from ${formatDateTime(first.timestamp)} to ${formatDateTime(last.timestamp)} is ${direction} ${formatNumber(Math.abs(delta), 2)} TAO with max drawdown ${formatNumber(maxDrawdown, 2)}%.${killSwitchText}`;
}

function renderPositions() {
  const items = Array.isArray(state.positions.data) ? state.positions.data : null;
  renderError("positions-error", state.positions.error);
  if (!items && !state.positions.error) {
    $("positions-body").innerHTML = placeholderRows(10, 2);
    $("positions-empty").classList.add("hidden");
    return;
  }
  if (!items || !items.length) {
    $("positions-body").innerHTML = "";
    $("positions-empty").classList.remove("hidden");
    return;
  }

  $("positions-empty").classList.add("hidden");
  $("positions-body").innerHTML = items
    .map((item) => {
      const returnDisplay = signedDisplay(item.return_pct, "%", 2);
      return `
        <tr>
          <td>${escapeHtml(String(item.netuid ?? "--"))}</td>
          <td>${escapeHtml(item.symbol || "--")}</td>
          <td>${escapeHtml(formatNumber(item.alpha_amount, 4))}</td>
          <td>${escapeHtml(formatNumber(item.entry_price_tao, 6))}</td>
          <td>${escapeHtml(formatNumber(item.last_price_tao, 6))}</td>
          <td>${escapeHtml(formatNumber(item.market_value_tao, 4))}</td>
          <td class="${returnDisplay.className}">${escapeHtml(returnDisplay.text)}</td>
          <td>${escapeHtml(formatNumber(item.peak_price_tao, 6))}</td>
          <td>${escapeHtml(item.score == null ? "--" : formatNumber(item.score, 2))}</td>
          <td>${escapeHtml(formatDateTime(item.updated_at))}</td>
        </tr>
      `;
    })
    .join("");
}

function renderFills() {
  const items = Array.isArray(state.fills.data?.items) ? state.fills.data.items : null;
  renderError("fills-error", state.fills.error);
  if (!items && !state.fills.error) {
    $("fills-body").innerHTML = placeholderRows(10, 2);
    $("fills-empty").classList.add("hidden");
    return;
  }
  if (!items || !items.length) {
    $("fills-body").innerHTML = "";
    $("fills-empty").classList.remove("hidden");
    return;
  }

  $("fills-empty").classList.add("hidden");
  $("fills-body").innerHTML = items
    .map((item) => {
      const sideClass = item.side === "buy" ? "badge-gain" : "badge-loss";
      return `
        <tr>
          <td>${escapeHtml(formatDateTime(item.created_at))}</td>
          <td><span class="badge ${sideClass}">${escapeHtml(String(item.side || "--")).toUpperCase()}</span></td>
          <td>${escapeHtml(String(item.netuid ?? "--"))}</td>
          <td>${escapeHtml(item.symbol || "--")}</td>
          <td>${escapeHtml(formatNumber(item.amount_tao, 4))}</td>
          <td>${escapeHtml(formatNumber(item.amount_alpha, 4))}</td>
          <td>${escapeHtml(formatNumber(item.price_tao, 6))}</td>
          <td>${escapeHtml(formatNumber(item.slippage_pct, 2))}%</td>
          <td>${escapeHtml(item.reason || "--")}</td>
          <td><span class="endpoint-chip">${escapeHtml(truncateMiddle(item.endpoint || "--", 22, 10))}</span></td>
        </tr>
      `;
    })
    .join("");
}

function renderDecisions() {
  const items = Array.isArray(state.decisions.data) ? state.decisions.data : null;
  renderError("decisions-error", state.decisions.error);
  if (!items && !state.decisions.error) {
    $("decisions-list").innerHTML = '<article class="decision-item skeleton-block"></article><article class="decision-item skeleton-block"></article>';
    $("decisions-empty").classList.add("hidden");
    return;
  }
  if (!items || !items.length) {
    $("decisions-list").innerHTML = "";
    $("decisions-empty").classList.remove("hidden");
    return;
  }

  $("decisions-empty").classList.add("hidden");
  $("decisions-list").innerHTML = items
    .map((item) => {
      const badgeClass = decisionBadgeClass(item.decision_type);
      const symbol = item.symbol || (item.netuid == null ? "System" : `SN${item.netuid}`);
      const scoreText = item.score == null ? "Score n/a" : `Score ${formatNumber(item.score, 2)}`;
      return `
        <article class="decision-item">
          <div class="decision-top">
            <div class="decision-title">
              <span class="badge ${badgeClass}">${escapeHtml(prettyDecisionType(item.decision_type))}</span>
              <span class="decision-symbol">${escapeHtml(symbol)}</span>
              <span class="value-chip">${escapeHtml(item.netuid == null ? "" : `Netuid ${item.netuid}`)}</span>
            </div>
            <span class="decision-time">${escapeHtml(formatDateTime(item.created_at))}</span>
          </div>
          <div class="decision-bottom">
            <span class="decision-reason">${escapeHtml(item.reason || "No reason supplied")}</span>
            <span class="decision-score">${escapeHtml(scoreText)}</span>
          </div>
        </article>
      `;
    })
    .join("");
}

function renderExport() {
  renderError("export-error", state.exportError);
  const list = $("export-results");
  if (!state.exportFiles) {
    list.innerHTML = "";
    return;
  }
  list.innerHTML = Object.entries(state.exportFiles)
    .map(([key, value]) => `<li>${escapeHtml(key)}: ${escapeHtml(String(value))}</li>`)
    .join("");
}

function setSuccess(resource, data) {
  state[resource].data = data;
  state[resource].error = null;
  state[resource].lastSuccessAt = Date.now();
  updateStaleBadges();
}

function setError(resource, error) {
  state[resource].error = describeError(error);
}

function updateStaleBadges() {
  Object.entries(STALE_BADGES).forEach(([resource, ids]) => {
    const isStale =
      Boolean(state[resource].lastSuccessAt) && Date.now() - state[resource].lastSuccessAt > POLL_INTERVALS[resource] * 2;
    ids.forEach((id) => $(id).classList.toggle("hidden", !isStale));
  });
}

function renderError(id, message) {
  const element = $(id);
  const hasMessage = Boolean(message);
  element.classList.toggle("hidden", !hasMessage);
  element.textContent = hasMessage ? message : "";
}

function updateRangeButtons() {
  document.querySelectorAll("[data-range]").forEach((button) => {
    button.classList.toggle("is-active", button.dataset.range === state.range);
  });
}

function setBadge(element, text, variantClass) {
  element.textContent = text;
  element.className = `badge ${variantClass}`;
}

function applyTone(element, text, toneClass) {
  element.textContent = text;
  element.classList.remove("skeleton-line", "value-positive", "value-negative", "value-neutral");
  if (toneClass) {
    element.classList.add(toneClass);
  }
}

function placeholderRows(columnCount, rowCount) {
  return Array.from({ length: rowCount }, () => `<tr><td colspan="${columnCount}"><div class="row-skeleton"></div></td></tr>`).join("");
}

function signedDisplay(value, suffix, digits) {
  const numericValue = Number(value);
  if (!Number.isFinite(numericValue)) {
    return { text: "--", className: "value-neutral" };
  }
  if (numericValue > 0) {
    return { text: `▲ ${formatNumber(numericValue, digits)}${suffix}`, className: "value-positive" };
  }
  if (numericValue < 0) {
    return { text: `▼ ${formatNumber(Math.abs(numericValue), digits)}${suffix}`, className: "value-negative" };
  }
  return { text: `■ ${formatNumber(0, digits)}${suffix}`, className: "value-neutral" };
}

function inverseDisplay(value, suffix, digits) {
  const numericValue = Number(value);
  if (!Number.isFinite(numericValue)) {
    return { text: "--", className: "value-neutral" };
  }
  if (numericValue > 0) {
    return { text: `▼ ${formatNumber(numericValue, digits)}${suffix}`, className: "value-negative" };
  }
  return { text: `■ ${formatNumber(0, digits)}${suffix}`, className: "value-neutral" };
}

function decisionBadgeClass(decisionType) {
  switch (decisionType) {
    case "fill":
      return "badge-gain";
    case "kill_switch":
    case "execution_failed":
    case "execution_rejected":
      return "badge-loss";
    default:
      return "badge-neutral";
  }
}

function prettyDecisionType(value) {
  return String(value || "unknown")
    .replace(/_/g, " ")
    .replace(/\b\w/g, (match) => match.toUpperCase());
}

function formatTao(value) {
  const numericValue = Number(value);
  if (!Number.isFinite(numericValue)) {
    return "--";
  }
  return `${formatNumber(numericValue, 2)} TAO`;
}

function formatNumber(value, digits) {
  const numericValue = Number(value);
  if (!Number.isFinite(numericValue)) {
    return "--";
  }
  return numericValue.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function formatDateTime(value) {
  if (!value) {
    return "Never";
  }
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "Unknown";
  }
  return dateTimeFormatter.format(date);
}

function describeError(error) {
  const message = error instanceof Error ? error.message : String(error);
  return `${message} at ${formatDateTime(new Date())}`;
}

async function fetchJson(url, options = {}) {
  const response = await fetch(url, {
    headers: {
      Accept: "application/json",
    },
    ...options,
  });
  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`);
  }
  return response.json();
}

function truncateMiddle(value, leading, trailing) {
  if (value.length <= leading + trailing + 3) {
    return value;
  }
  return `${value.slice(0, leading)}...${value.slice(-trailing)}`;
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function $(id) {
  const element = document.getElementById(id);
  if (!element) {
    throw new Error(`Missing element: ${id}`);
  }
  return element;
}







