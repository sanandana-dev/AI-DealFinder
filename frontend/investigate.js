/**
 * DealFinder — Deal Investigation UI & Pure Render Functions
 * High-fidelity, deterministic Deal Intelligence UI components.
 */

// Helper: HTML Escaping for security
function escapeHTML(str) {
  if (str === null || str === undefined) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

// Helper: INR Currency Formatter
function fmtINR(val) {
  if (val === null || val === undefined || isNaN(val)) return '₹—';
  try {
    return new Intl.NumberFormat('en-IN', {
      style: 'currency',
      currency: 'INR',
      maximumFractionDigits: 0
    }).format(val);
  } catch (_) {
    return '₹' + Number(val).toLocaleString('en-IN');
  }
}

// Helper: Provenance Badge HTML
function renderProvenanceBadge(prov) {
  const p = (prov || 'UNAVAILABLE').toUpperCase();
  if (p === 'OBSERVED') {
    return '<span class="prov-badge prov-observed" title="Directly observed on store page">● OBSERVED</span>';
  } else if (p === 'ESTIMATED') {
    return '<span class="prov-badge prov-estimated" title="Estimated from available data">○ ESTIMATED</span>';
  } else if (p === 'PREDICTED') {
    return '<span class="prov-badge prov-predicted" title="Statistically predicted">┄ PREDICTED</span>';
  } else {
    return '<span class="prov-badge prov-unavailable" title="Data unavailable">✕ UNAVAILABLE</span>';
  }
}

// 1. Render Stages / Stepper
function renderStages(state) {
  const stageDefs = [
    { key: 'detected', label: 'URL Verified' },
    { key: 'product_page', label: 'Product Details' },
    { key: 'other_stores', label: 'Other Stores' },
    { key: 'history', label: 'Price History' },
    { key: 'analysis', label: 'Deal Score & Verdict' }
  ];

  const currentStage = state.stage || 'detected';
  const isCompleted = state.status === 'completed' || state.status === 'partial';
  const isFailed = state.status === 'failed' || state.status === 'unsupported';

  let currentIdx = stageDefs.findIndex(s => s.key === currentStage);
  if (currentIdx === -1) currentIdx = 0;
  if (isCompleted) currentIdx = stageDefs.length;

  let html = '<div class="investigate-stepper" id="investigate-stepper">';
  stageDefs.forEach((step, idx) => {
    let statusClass = 'pending';
    let icon = String(idx + 1);

    if (idx < currentIdx || (isCompleted && !isFailed)) {
      statusClass = 'completed';
      icon = '✓';
    } else if (idx === currentIdx && !isFailed) {
      statusClass = 'active';
      icon = '<span class="spinner-inline"></span>';
    } else if (isFailed && idx === currentIdx) {
      statusClass = 'failed';
      icon = '✕';
    }

    html += `
      <div class="stepper-item ${statusClass}">
        <div class="stepper-circle">${icon}</div>
        <div class="stepper-label">${escapeHTML(step.label)}</div>
      </div>
    `;
    if (idx < stageDefs.length - 1) {
      const lineClass = idx < currentIdx ? 'completed' : 'pending';
      html += `<div class="stepper-line ${lineClass}"></div>`;
    }
  });
  html += '</div>';
  return html;
}

// 2. Render Source Product
function renderProduct(state) {
  const prod = state.result && state.result.product;
  if (!prod) {
    return `
      <div class="investigate-card skeleton-box">
        <div class="skeleton-line" style="width: 40%; height: 24px; margin-bottom: 12px;"></div>
        <div class="skeleton-line" style="width: 80%; height: 16px; margin-bottom: 8px;"></div>
        <div class="skeleton-line" style="width: 60%; height: 16px;"></div>
      </div>
    `;
  }

  const prov = prod.provenance || {};
  const priceProv = renderProvenanceBadge(prov.price || 'OBSERVED');
  const safeImg = prod.image_url && /^https?:\/\//i.test(prod.image_url) ? escapeHTML(prod.image_url) : '';
  const safeUrl = prod.url && /^https?:\/\//i.test(prod.url) ? escapeHTML(prod.url) : '#';

  const specsList = prod.key_specs ? Object.entries(prod.key_specs).map(([k, v]) => `
    <span class="spec-chip"><strong>${escapeHTML(k)}:</strong> ${escapeHTML(v)}</span>
  `).join('') : '';

  let priceHtml = '';
  if (prod.price !== null && prod.price !== undefined) {
    priceHtml = `
      <div class="prod-price-hero">
        <span class="price-val">${fmtINR(prod.price)}</span>
        ${prod.mrp && prod.mrp > prod.price ? `<span class="mrp-val"><del>${fmtINR(prod.mrp)}</del></span>` : ''}
        ${prod.displayed_discount_pct ? `<span class="discount-pill">${Math.round(prod.displayed_discount_pct)}% off</span>` : ''}
        ${priceProv}
      </div>
    `;
  } else {
    priceHtml = `
      <div class="prod-price-hero">
        <span class="price-val text-muted">Price Unavailable</span>
        ${renderProvenanceBadge('UNAVAILABLE')}
      </div>
    `;
  }

  const ratingHtml = prod.product_rating !== null && prod.product_rating !== undefined
    ? `<div class="rating-badge">★ ${prod.product_rating.toFixed(1)} ${prod.review_count ? `(${prod.review_count.toLocaleString('en-IN')} reviews)` : ''}</div>`
    : '';

  return `
    <div class="investigate-card product-summary-card">
      <div class="product-summary-grid">
        ${safeImg ? `<div class="prod-thumb-wrap"><img src="${safeImg}" alt="${escapeHTML(prod.title)}" class="prod-thumb" /></div>` : ''}
        <div class="prod-details">
          <div class="prod-meta-top">
            <span class="store-badge store-${escapeHTML((prod.store_id || '').toLowerCase())}">${escapeHTML(prod.store_name || prod.store_id || 'Store')}</span>
            ${prod.brand ? `<span class="brand-tag">${escapeHTML(prod.brand)}</span>` : ''}
            ${ratingHtml}
          </div>
          <h2 class="prod-title"><a href="${safeUrl}" target="_blank" rel="noopener noreferrer">${escapeHTML(prod.title || 'Product Listing')}</a></h2>
          ${priceHtml}
          <div class="prod-availability">
            Status: <span class="avail-${escapeHTML((prod.availability || 'unknown').toLowerCase())}">${escapeHTML(prod.availability || 'Unknown')}</span>
            ${prod.seller_name ? ` • Seller: <strong>${escapeHTML(prod.seller_name)}</strong>` : ''}
          </div>
          ${specsList ? `<div class="prod-specs-row">${specsList}</div>` : ''}
        </div>
      </div>
    </div>
  `;
}

// 3. Render Cross-Store Price Ladder
function renderStoreLadder(state) {
  const stores = state.result && state.result.stores;
  if (!stores || stores.length === 0) {
    if (state.stage === 'detected' || state.stage === 'product_page') {
      return `
        <div class="investigate-card">
          <h3 class="section-heading">Cross-Store Price Comparison</h3>
          <p class="text-muted"><span class="spinner-inline"></span> Searching other retailers in parallel...</p>
        </div>
      `;
    }
    return `
      <div class="investigate-card">
        <h3 class="section-heading">Cross-Store Price Comparison</h3>
        <p class="text-muted">No cross-store comparisons available for this item.</p>
      </div>
    `;
  }

  const sourceProd = (state.result && state.result.product) || {};
  const sourcePrice = sourceProd.price;

  let rowsHtml = '';
  stores.forEach(st => {
    const isAvail = st.state === 'AVAILABLE';
    const matchClassBadge = st.match_class === 'SAME'
      ? '<span class="match-badge match-same">Same Product</span>'
      : st.match_class === 'SIMILAR'
        ? '<span class="match-badge match-similar">Similar Model</span>'
        : '<span class="match-badge match-none">Different</span>';

    const safeUrl = st.url && /^https?:\/\//i.test(st.url) ? escapeHTML(st.url) : null;
    let diffHtml = '—';
    if (isAvail && sourcePrice && st.price) {
      const diff = st.price - sourcePrice;
      if (diff < 0) {
        diffHtml = `<span class="diff-cheaper">${fmtINR(Math.abs(diff))} cheaper</span>`;
      } else if (diff > 0) {
        diffHtml = `<span class="diff-pricier">+${fmtINR(diff)} higher</span>`;
      } else {
        diffHtml = `<span class="diff-equal">Same price</span>`;
      }
    }

    rowsHtml += `
      <tr class="store-ladder-row ${!isAvail ? 'row-muted' : ''}">
        <td class="store-cell">
          <strong>${escapeHTML(st.store_name || st.store_id)}</strong>
          ${matchClassBadge}
        </td>
        <td class="price-cell">
          ${isAvail && st.price ? `<strong>${fmtINR(st.price)}</strong>` : `<span class="text-muted">${escapeHTML(st.state)}</span>`}
          ${st.mrp && isAvail ? `<div class="cell-sub"><del>${fmtINR(st.mrp)}</del></div>` : ''}
        </td>
        <td class="diff-cell">${diffHtml}</td>
        <td class="status-cell">
          ${isAvail ? `<span class="badge-stock in-stock">In Stock</span>` : `<span class="text-muted reason-note">${escapeHTML(st.reason || st.state)}</span>`}
        </td>
        <td class="action-cell">
          ${safeUrl ? `<a href="${safeUrl}" target="_blank" rel="noopener noreferrer" class="btn-store-visit">View Deal ↗</a>` : '—'}
        </td>
      </tr>
    `;
  });

  return `
    <div class="investigate-card">
      <div class="card-header-row">
        <h3 class="section-heading">Cross-Store Price Ladder</h3>
        <span class="header-sub">Parallel multi-retailer verification</span>
      </div>
      <div class="table-responsive">
        <table class="data-table ladder-table">
          <thead>
            <tr>
              <th>Store & Match</th>
              <th>Price</th>
              <th>vs. This Listing</th>
              <th>Status</th>
              <th>Link</th>
            </tr>
          </thead>
          <tbody>
            ${rowsHtml}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

// 4. Render Price History & Windows
function renderHistory(state, activeTab = '30d') {
  const hist = state.result && state.result.history;
  if (!hist || !hist.windows) {
    if (state.stage === 'detected' || state.stage === 'product_page' || state.stage === 'other_stores') {
      return `
        <div class="investigate-card">
          <h3 class="section-heading">Empirical Price History</h3>
          <p class="text-muted"><span class="spinner-inline"></span> Aggregating calendar-day observations...</p>
        </div>
      `;
    }
    return `
      <div class="investigate-card">
        <h3 class="section-heading">Empirical Price History</h3>
        <div class="empty-box">Not enough historical data yet.</div>
      </div>
    `;
  }

  const windows = hist.windows || {};
  const currentWin = windows[activeTab] || windows['30d'] || windows['7d'] || {};
  const scope = hist.scope || 'none';
  const scopeLabel = scope === 'store'
    ? 'Single-Store Historical Baseline'
    : scope === 'variant_market'
      ? 'Market-Wide Baseline (Across Stores)'
      : 'No verified history baseline';

  // Tabs
  const tabKeys = ['7d', '30d', '90d', '180d'];
  const tabsHtml = tabKeys.map(k => {
    const w = windows[k] || {};
    const obs = w.observed_days || 0;
    const total = w.window_days || parseInt(k, 10);
    const isAct = k === activeTab ? 'active' : '';
    return `
      <button type="button" class="hist-tab-btn ${isAct}" onclick="switchHistoryTab('${k}')">
        ${k.toUpperCase()}
        <span class="tab-obs-count">${obs} of ${total} days</span>
      </button>
    `;
  }).join('');

  // Stats content
  let statsHtml = '';
  if (currentWin.sufficient) {
    statsHtml = `
      <div class="hist-stats-grid">
        <div class="hist-stat-box">
          <div class="stat-lbl">Average Price</div>
          <div class="stat-val">${fmtINR(currentWin.avg)}</div>
        </div>
        <div class="hist-stat-box">
          <div class="stat-lbl">Lowest Observed</div>
          <div class="stat-val stat-val-low">${fmtINR(currentWin.low)}</div>
        </div>
        <div class="hist-stat-box">
          <div class="stat-lbl">Highest Observed</div>
          <div class="stat-val stat-val-high">${fmtINR(currentWin.high)}</div>
        </div>
        <div class="hist-stat-box">
          <div class="stat-lbl">Observed Trend</div>
          <div class="stat-val trend-${escapeHTML(currentWin.trend || 'flat')}">${escapeHTML((currentWin.trend || 'flat').toUpperCase())}</div>
        </div>
      </div>
    `;
  } else {
    statsHtml = `
      <div class="empty-box" style="padding: 18px;">
        <span class="empty-icon">📊</span>
        <strong>Not enough historical data yet.</strong>
        <p class="text-muted" style="margin-top: 4px;">At least 3 calendar-day observations are required to calculate empirical statistics.</p>
      </div>
    `;
  }

  return `
    <div class="investigate-card">
      <div class="card-header-row">
        <div>
          <h3 class="section-heading">Empirical Price History</h3>
          <span class="header-sub">${escapeHTML(scopeLabel)}</span>
        </div>
        <div class="hist-tabs-row">${tabsHtml}</div>
      </div>
      <div class="hist-body">
        ${statsHtml}
        <div id="investigate-chart-container" style="width: 100%; height: 200px; margin-top: 16px; position: relative;">
          <!-- Chart rendered by controller -->
        </div>
      </div>
    </div>
  `;
}

// 5. Render Deal Score & 5 Component Bars
function renderScore(state) {
  const sc = state.result && state.result.score;
  if (!sc) {
    return `
      <div class="investigate-card">
        <h3 class="section-heading">Deterministic Deal Score</h3>
        <p class="text-muted"><span class="spinner-inline"></span> Computing canonical score...</p>
      </div>
    `;
  }

  const scoreVal = sc.total !== null && sc.total !== undefined ? Math.round(sc.total) : null;
  const band = sc.bands || 'Not enough data';
  const coverage = Math.round((sc.coverage || 0) * 100);

  // Grouped bars: Price (P+X), History (H), Discount (D), Seller (S), Availability (A)
  const components = sc.components || [];
  const getComp = (name) => components.find(c => c.name === name);

  const compP = getComp('price_position');
  const compX = getComp('cross_store_position');
  const compH = getComp('historical_range');
  const compD = getComp('discount_credibility');
  const compS = getComp('seller_rating');
  const compA = getComp('availability');
  const compM = getComp('match_confidence');
  const compT = getComp('freshness');

  // Helper to render a score component bar
  const renderBar = (label, val, note) => {
    if (val === null || val === undefined) {
      return `
        <div class="score-bar-row">
          <div class="score-bar-header">
            <span>${escapeHTML(label)}</span>
            <span class="text-muted">Not enough data</span>
          </div>
          <div class="progress-track"><div class="progress-fill hatched"></div></div>
        </div>
      `;
    }
    const clamped = Math.max(0, Math.min(100, Math.round(val)));
    return `
      <div class="score-bar-row">
        <div class="score-bar-header">
          <span>${escapeHTML(label)}</span>
          <span class="score-bar-val"><strong>${clamped}</strong>/100</span>
        </div>
        <div class="progress-track">
          <div class="progress-fill" style="width: ${clamped}%;"></div>
        </div>
        ${note ? `<div class="bar-note">${escapeHTML(note)}</div>` : ''}
      </div>
    `;
  };

  // Blended price score for display
  let priceScore = null;
  if (compP && compP.value !== null && compX && compX.value !== null) {
    priceScore = (compP.value * 0.55) + (compX.value * 0.45);
  } else if (compP && compP.value !== null) {
    priceScore = compP.value;
  } else if (compX && compX.value !== null) {
    priceScore = compX.value;
  }

  return `
    <div class="investigate-card">
      <div class="card-header-row">
        <div>
          <h3 class="section-heading">Deterministic Deal Score</h3>
          <span class="header-sub">Empirical multi-factor breakdown (Coverage: ${coverage}%)</span>
        </div>
        <div class="score-badge-box band-${escapeHTML(band.toLowerCase().replace(/\s+/g, '-'))}">
          <div class="score-num">${scoreVal !== null ? scoreVal : '—'}</div>
          <div class="score-band">${escapeHTML(band)}</div>
        </div>
      </div>
      <div class="score-bars-container">
        ${renderBar('Price vs. Baseline & Stores', priceScore, 'Evaluates own-store 30d average & cross-retailer competition')}
        ${renderBar('Historical Position (90-Day Range)', compH ? compH.value : null, compH ? compH.note : null)}
        ${renderBar('Discount Credibility', compD ? compD.value : null, compD ? compD.note : null)}
        ${renderBar('Seller Verification', compS ? compS.value : null, compS ? compS.note : null)}
        ${renderBar('Stock & Availability', compA ? compA.value : null, compA ? compA.note : null)}
      </div>
      <div class="data-conf-row">
        <span>Data Confidence:</span>
        <span class="conf-item">Match: <strong>${compM && compM.value !== null ? Math.round(compM.value) + '%' : '—'}</strong></span>
        <span class="conf-item">Freshness: <strong>${compT && compT.value !== null ? Math.round(compT.value) + '%' : '—'}</strong></span>
      </div>
    </div>
  `;
}

// 6. Render Decision & Verdict
function renderVerdict(state) {
  const verd = state.result && state.result.verdict;
  if (!verd) {
    return `
      <div class="investigate-card">
        <h3 class="section-heading">Deal Verdict</h3>
        <p class="text-muted"><span class="spinner-inline"></span> Evaluating evidence-based decision rules...</p>
      </div>
    `;
  }

  const dec = (verd.decision || 'WAIT').toUpperCase();
  let boxClass = 'verdict-wait';
  let badgeText = 'WAIT FOR BETTER PRICE';
  if (dec === 'BUY_NOW') {
    boxClass = 'verdict-buy_now';
    badgeText = 'BUY NOW — VERIFIED DEAL';
  } else if (dec === 'AVOID') {
    boxClass = 'verdict-avoid';
    badgeText = 'AVOID — UNFAVORABLE LISTING';
  } else if (dec === 'UNAVAILABLE') {
    boxClass = 'verdict-insufficient_data';
    badgeText = 'UNAVAILABLE';
  } else {
    boxClass = 'verdict-wait';
    badgeText = 'WAIT — INSUFFICIENT ADVANTAGE';
  }

  const conf = verd.confidence || 0;
  const evLevel = verd.evidence_level || 'limited';

  const reasons = verd.reasons || [];
  const reasonsHtml = reasons.map(r => {
    const polClass = r.polarity === 'positive' ? 'pol-pos' : r.polarity === 'negative' ? 'pol-neg' : 'pol-neu';
    const polIcon = r.polarity === 'positive' ? '✓' : r.polarity === 'negative' ? '✕' : 'ℹ';
    return `
      <li class="reason-item ${polClass}">
        <span class="reason-icon">${polIcon}</span>
        <span class="reason-text">${escapeHTML(r.text)}</span>
      </li>
    `;
  }).join('');

  return `
    <div class="investigate-card verdict-card">
      <div class="verdict-box ${boxClass}">
        <div class="verdict-header">
          <span class="verdict-title">${escapeHTML(badgeText)}</span>
          <div class="verdict-conf-pill">Confidence: <strong>${conf}%</strong> (${escapeHTML(evLevel)})</div>
        </div>
        ${reasonsHtml ? `<ul class="verdict-reasons-list">${reasonsHtml}</ul>` : ''}
      </div>
    </div>
  `;
}

// 7. Render MRP & Discount Intelligence
function renderMrpFindings(state) {
  const findings = (state.result && state.result.mrp_findings) || [];
  if (findings.length === 0) {
    return `
      <div class="investigate-card">
        <h3 class="section-heading">Discount & MRP Intelligence</h3>
        <p class="text-muted">No unusual MRP or discount patterns detected in observed history.</p>
      </div>
    `;
  }

  const itemsHtml = findings.map(f => {
    const sev = (f.severity || 'info').toLowerCase();
    const sevBadge = `<span class="sev-badge sev-${escapeHTML(sev)}">${escapeHTML(sev.toUpperCase())}</span>`;
    return `
      <div class="mrp-finding-item sev-border-${escapeHTML(sev)}">
        <div class="finding-top">
          ${sevBadge}
          <strong class="finding-code">${escapeHTML(f.code || 'FINDING')}</strong>
        </div>
        <p class="finding-msg">${escapeHTML(f.message)}</p>
      </div>
    `;
  }).join('');

  return `
    <div class="investigate-card">
      <div class="card-header-row">
        <h3 class="section-heading">Discount & MRP Intelligence</h3>
        <span class="header-sub">Empirical anomaly detection</span>
      </div>
      <div class="findings-list">${itemsHtml}</div>
    </div>
  `;
}

// 8. Render Errors
function renderError(state) {
  const errCode = state.error || 'unknown_error';
  let title = 'Investigation Error';
  let desc = state.message || 'An error occurred while investigating this deal.';

  if (errCode === 'store_not_supported_yet') {
    title = 'Store Recognized But Not Supported Yet';
    desc = 'DealFinder recognized this retailer (e.g. Myntra, Ajio, or Meesho), but native deal investigation is not supported yet for this store. Supported stores: Amazon.in, Flipkart, and Croma.';
  } else if (errCode === 'unsupported_store') {
    title = 'Unsupported Store';
    desc = 'DealFinder currently supports deal investigation for Amazon.in, Flipkart, and Croma. Please paste a link from one of these retailers.';
  } else if (errCode === 'invalid_url') {
    title = 'Invalid Product URL';
    desc = 'The link you provided is not a valid or secure product link. Please check the URL and try again.';
  } else if (errCode === 'rate_limited') {
    title = 'Rate Limit Reached';
    desc = 'Too many investigations requested from this connection. Please wait a moment before trying again.';
  }

  return `
    <div class="investigate-card error-card">
      <div class="error-icon-box">⚠️</div>
      <h3 class="error-title">${escapeHTML(title)}</h3>
      <p class="error-desc">${escapeHTML(desc)}</p>
      <div class="error-actions" style="margin-top: 16px;">
        <button onclick="window.location.hash='#dashboard'" class="btn-primary-nav">Return to Dashboard</button>
      </div>
    </div>
  `;
}

// Global Controller State
const InvestigateController = {
  activeId: null,
  activeUrl: null,
  pollTimer: null,
  activeTab: '30d',
  startTime: null,
  maxWaitMs: 45000,
  chartInstance: null
};

// Start or resume an investigation flow
async function startInvestigationFlow(targetUrl) {
  const container = document.getElementById('investigate-content-container');
  if (!container) return;

  InvestigateController.activeUrl = targetUrl;
  InvestigateController.startTime = Date.now();
  if (InvestigateController.pollTimer) {
    clearInterval(InvestigateController.pollTimer);
    InvestigateController.pollTimer = null;
  }

  // Render initial loading skeleton
  container.innerHTML = `
    <div class="investigate-loading-wrap">
      ${renderStages({ stage: 'detected', status: 'running' })}
      <div class="investigate-spinner-wrap">
        <div class="scanner-live-spinner" style="width: 32px; height: 32px; margin: 0 auto 16px;"></div>
        <h3>Initiating Deal Intelligence Scan</h3>
        <p class="text-muted">Resolving canonical store identity and checking SSRF security boundaries...</p>
      </div>
    </div>
  `;

  try {
    const apiBase = typeof API_BASE !== 'undefined' ? API_BASE : '/api/v1';
    const resp = await fetch(`${apiBase}/investigate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: targetUrl })
    });

    const data = await resp.json();

    if (!resp.ok) {
      container.innerHTML = renderError({ error: data.detail && data.detail.error ? data.detail.error : 'invalid_url', message: data.detail && data.detail.message ? data.detail.message : resp.statusText });
      return;
    }

    InvestigateController.activeId = data.investigation_id;

    if (data.status === 'completed' && data.result) {
      renderInvestigationView({ ...data, stage: 'analysis' });
      return;
    }

    // Begin polling
    InvestigateController.pollTimer = setInterval(pollInvestigationProgress, 1000);
    pollInvestigationProgress();
  } catch (err) {
    container.innerHTML = renderError({ error: 'fetch_failed', message: err.message });
  }
}

// Poll status
async function pollInvestigationProgress() {
  const id = InvestigateController.activeId;
  const container = document.getElementById('investigate-content-container');
  if (!id || !container) return;

  // Timeout check
  if (Date.now() - InvestigateController.startTime > InvestigateController.maxWaitMs) {
    clearInterval(InvestigateController.pollTimer);
    InvestigateController.pollTimer = null;
  }

  try {
    const apiBase = typeof API_BASE !== 'undefined' ? API_BASE : '/api/v1';
    const resp = await fetch(`${apiBase}/investigate/${id}`);
    if (!resp.ok) return;

    const data = await resp.json();
    renderInvestigationView(data);

    if (data.status === 'completed' || data.status === 'partial' || data.status === 'failed' || data.status === 'unsupported') {
      if (InvestigateController.pollTimer) {
        clearInterval(InvestigateController.pollTimer);
        InvestigateController.pollTimer = null;
      }
    }
  } catch (_) {}
}

// Render the complete investigation view from state
function renderInvestigationView(state) {
  const container = document.getElementById('investigate-content-container');
  if (!container) return;

  if (state.status === 'failed' || state.status === 'unsupported') {
    container.innerHTML = `
      ${renderStages(state)}
      ${renderError({ error: state.error || 'investigation_failed', message: state.error })}
    `;
    return;
  }

  let html = renderStages(state);

  // Stale notice if served from cache
  if (state.meta && state.meta.served_from_cache) {
    html += `
      <div class="cache-notice-banner">
        <span>⚡ Cached result (${Math.round((state.meta.duration_ms || 0)/1000)}s old)</span>
        <button onclick="startInvestigationFlow('${escapeHTML(InvestigateController.activeUrl)}')" class="btn-refresh-cache">Refresh Live</button>
      </div>
    `;
  }

  html += renderProduct(state);
  html += renderVerdict(state);
  html += renderScore(state);
  html += renderStoreLadder(state);
  html += renderHistory(state, InvestigateController.activeTab);
  html += renderMrpFindings(state);

  container.innerHTML = html;

  // Render or update chart if history points exist
  renderInvestigateChart(state);
}

// Tab Switcher
function switchHistoryTab(tab) {
  InvestigateController.activeTab = tab;
  // Re-fetch current data from cache or poll response
  pollInvestigationProgress();
}

// Render Chart
function renderInvestigateChart(state) {
  const hist = state.result && state.result.history;
  const chartBox = document.getElementById('investigate-chart-container');
  if (!chartBox || !hist || !hist.daily || hist.daily.length === 0) return;

  // Simple clean SVG line chart if Chart.js is not loaded
  const pts = hist.daily.map(d => ({ date: d.day, price: d.last_price || d.sum_price / (d.obs_count || 1) }));
  if (pts.length < 2) return;

  const prices = pts.map(p => p.price);
  const minP = Math.min(...prices);
  const maxP = Math.max(...prices);
  const range = maxP - minP || 1;

  const w = chartBox.clientWidth || 600;
  const h = 180;
  const pad = 24;

  const pointsSvg = pts.map((p, idx) => {
    const x = pad + (idx / (pts.length - 1)) * (w - pad * 2);
    const y = h - pad - ((p.price - minP) / range) * (h - pad * 2);
    return `${x},${y}`;
  }).join(' ');

  chartBox.innerHTML = `
    <svg width="100%" height="${h}" viewBox="0 0 ${w} ${h}" style="overflow: visible;">
      <polyline fill="none" stroke="var(--brand-orange, #f97316)" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" points="${pointsSvg}" />
    </svg>
  `;
}

// Module export for Node.js testing
if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    renderStages,
    renderProduct,
    renderStoreLadder,
    renderHistory,
    renderScore,
    renderVerdict,
    renderMrpFindings,
    renderError,
    escapeHTML,
    fmtINR,
    renderProvenanceBadge
  };
}
