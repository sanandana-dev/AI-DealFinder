/**
 * DealFinder — ULTRA Buyer Intelligence UI
 * Server-gated Buyer Intelligence for ULTRA plans only.
 *
 * Security contract (mirrors the backend):
 *   * The decision to show or hide intelligence is made by reading the
 *     authenticated plan, and the backend re-verifies every call; a forged
 *     localStorage plan is harmless because the /api/ultra endpoints return
 *     the exact ultra/forbidden 403 payload for FREE/PRO callers.
 *   * We never store or render intelligence received from a 403 response.
 *   * All values rendered here originate from persisted deterministic
 *     verification data — no client-side fabrication.
 */
(function () {
  'use strict';

  // --- universal helpers (kept local so this file can be unit-tested in a
  // node sandbox without the rest of app.js) ---------------------------------
  function esc(str) {
    if (str === null || str === undefined) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function inr(val) {
    if (val === null || val === undefined || isNaN(val)) return '₹—';
    try {
      return new Intl.NumberFormat('en-IN', {
        style: 'currency', currency: 'INR', maximumFractionDigits: 0,
      }).format(val);
    } catch (_) {
      return '₹' + Number(val).toLocaleString('en-IN');
    }
  }

  function getApiBase() {
    if (typeof window !== 'undefined' && window.API_BASE) return window.API_BASE;
    return 'http://127.0.0.1:8000/api/v1';
  }

  function getPlan() {
    if (typeof window !== 'undefined' && typeof window.getCurrentPlan === 'function') {
      try { return String(window.getCurrentPlan() || 'free').toLowerCase(); } catch (_) {}
    }
    try {
      const raw = localStorage.getItem('dealfinder_auth_user');
      if (raw) {
        const u = JSON.parse(raw);
        return String(u.plan || u.tier || 'free').toLowerCase();
      }
    } catch (_) {}
    return 'free';
  }

  function authToken() {
    if (typeof window !== 'undefined' && window.AppState && window.AppState.authToken) {
      return window.AppState.authToken;
    }
    try { return localStorage.getItem('dealfinder_auth_token'); } catch (_) { return null; }
  }

  function hasUltra() {
    return getPlan() === 'ultra';
  }

  // --- status badges --------------------------------------------------------
  function statusChip(status) {
    const s = String(status || 'UNKNOWN').toUpperCase();
    const cls = s === 'VERIFIED' ? 'ultra-chip ultra-chip-green'
      : s === 'VIOLATED' ? 'ultra-chip ultra-chip-red'
      : s === 'PASS' ? 'ultra-chip ultra-chip-green'
      : s === 'FAIL' ? 'ultra-chip ultra-chip-red'
      : s === 'NO_REQUIREMENTS' || s === 'INSUFFICIENT_DATA' ? 'ultra-chip ultra-chip-neutral'
      : 'ultra-chip ultra-chip-amber';
    return `<span class="${cls}">${esc(s.replace(/_/g, ' '))}</span>`;
  }

  function iv(v) { return v === null || v === undefined ? 'Not verified' : esc(String(v)); }

  // --- gating ---------------------------------------------------------------
  function lockCard(featureKey) {
    const title = (typeof window !== 'undefined' && window.FEATURE_TITLES && window.FEATURE_TITLES[featureKey])
      ? window.FEATURE_TITLES[featureKey] : 'ULTRA Buyer Intelligence';
    const action = typeof window !== 'undefined' && typeof window.showFeatureLockedPrompt === 'function'
      ? `onclick="window.showFeatureLockedPrompt('${featureKey}');"`
      : `onclick="window.UltraIntelligence && window.UltraIntelligence.promptUpgrade();"`;
    return `
      <div class="ultra-lock-card">
        <div class="ultra-lock-icon">🔒</div>
        <div>
          <div class="ultra-lock-title">${esc(title)}</div>
          <div class="ultra-lock-sub">Verify specs, true cost and eligibility for every pick before you pay. Available exclusively on the ULTRA plan.</div>
          <button type="button" class="ultra-lock-cta" ${action}>Upgrade to ULTRA</button>
        </div>
      </div>`;
  }

  function promptUpgrade() {
    if (typeof window !== 'undefined' && typeof window.openPlanUpgradeModal === 'function') {
      window.openPlanUpgradeModal('ultra_intelligence');
    } else {
      const modal = document.getElementById('modal-plan-upgrade');
      if (modal) modal.style.display = 'flex';
    }
  }

  // --- pure render blocks ---------------------------------------------------
  function renderVerificationBlock(cfg, product) {
    const fields = (cfg && cfg.fields) || [];
    const rows = fields.map(f => `
      <div class="ultra-spec-row">
        <span class="ultra-spec-label">${esc(String(f.field).replace(/_/g, ' '))}</span>
        <span class="ultra-spec-value">${iv(f.found)}</span>
        ${statusChip(f.status)}
      </div>`).join('');
    const specs = (product && product.specifications) || {};
    const extra = Object.keys(specs).filter(k => !fields.some(f => f.field === k))
      .map(k => `
        <div class="ultra-spec-row">
          <span class="ultra-spec-label">${esc(k.replace(/_/g, ' '))}</span>
          <span class="ultra-spec-value">${iv(specs[k])}</span>
          <span class="ultra-chip ultra-chip-neutral">KNOWN</span>
        </div>`).join('');
    return `
      <div class="ultra-block">
        <div class="ultra-block-head">
          <span>🛡️ Spec Verification</span>
          ${statusChip((cfg && (cfg.overall_status || cfg.verification_status)) || 'INSUFFICIENT_DATA')}
        </div>
        <div class="ultra-spec-list">
          ${rows || '<div class="ultra-empty">No mandatory requirements were detected for this query.</div>'}
          ${extra}
        </div>
      </div>`;
  }

  function renderEligibilityBlock(flags) {
    if (!flags) return '';
    const status = flags.ineligible_for_recommendation ? 'FAIL' : 'PASS';
    const chip = status === 'FAIL'
      ? '<span class="ultra-chip ultra-chip-red">INELIGIBLE — NOT RECOMMENDED</span>'
      : '<span class="ultra-chip ultra-chip-green">ELIGIBLE — RECOMMENDED</span>';
    const details = (flags.violated_fields || []).map(f => `Violates <strong>${esc(f.replace(/_/g, ' '))}</strong>`);
    const unverified = (flags.unverified_fields || []).map(f => esc(f.replace(/_/g, ' ')));
    return `
      <div class="ultra-block">
        <div class="ultra-block-head"><span>⚖️ Recommendation Eligibility</span>${chip}</div>
        <div class="ultra-elig-detail">
          ${details.length ? `<div class="ultra-warn">${details.join(' · ')}</div>` : ''}
          ${unverified.length ? `<div class="ultra-muted">Unverified: ${unverified.join(', ')}</div>` : ''}
          ${!details.length && !unverified.length ? '<div class="ultra-muted">All stated requirements are satisfied by verified data.</div>' : ''}
        </div>
      </div>`;
  }

  function renderCostBlock(cost) {
    if (!cost) return '';
    const saved = (cost.instant_discounts && cost.instant_discounts.total) || 0;
    return `
      <div class="ultra-block">
        <div class="ultra-block-head">
          <span>💰 True Cost Intelligence</span>
          ${statusChip(cost.cost_profile_status || 'UNVERIFIED')}
        </div>
        <div class="ultra-cost-grid">
          <div class="ultra-cost-cell">
            <div class="ultra-cost-label">Listed Price</div>
            <div class="ultra-cost-value">${inr(cost.listed_price)}</div>
          </div>
          <div class="ultra-cost-cell">
            <div class="ultra-cost-label">Upfront Payable</div>
            <div class="ultra-cost-value">${inr(cost.upfront_payable)}</div>
            <div class="ultra-muted">incl. verified fees</div>
          </div>
          <div class="ultra-cost-cell">
            <div class="ultra-cost-label">After Cashback</div>
            <div class="ultra-cost-value">${inr(cost.potential_effective_cost)}</div>
            <div class="ultra-muted">${inr(cost.cashback && cost.cashback.effective_value)} verified cashback</div>
          </div>
          <div class="ultra-cost-cell">
            <div class="ultra-cost-label">Instant Discounts</div>
            <div class="ultra-cost-value ultra-green">−${inr(saved)}</div>
          </div>
        </div>
        ${(cost.unverified_components || []).length ? `
          <div class="ultra-muted" style="margin-top:8px;">Unverified components: ${cost.unverified_components.map(esc).join(', ')} — treated as estimate, never assumed ₹0.</div>` : ''}
      </div>`;
  }

  function renderPolicyBlock(policy) {
    if (!policy) return '';
    const dims = Object.keys(policy.dimensions || {}).map(k => {
      const d = policy.dimensions[k];
      return `
        <div class="ultra-spec-row">
          <span class="ultra-spec-label">${esc(k.replace(/_/g, ' '))}</span>
          <span class="ultra-spec-value">${esc(d.detail || '')}</span>
          ${statusChip(d.status)}
        </div>`;
    }).join('');
    return `
      <div class="ultra-block">
        <div class="ultra-block-head">
          <span>🛡️ Warranty / Return / Seller Guard</span>
          ${statusChip(policy.overall_policy_status || 'UNVERIFIED')}
        </div>
        <div class="ultra-spec-list">${dims}</div>
      </div>`;
  }

  function renderNegotiationBlock(neg) {
    if (!neg) return '';
    const levers = (neg.levers || []).map(l => `
      <div class="ultra-lever">
        <span class="ultra-lever-label">${esc(l.label || l.id || '')}</span>
        <span class="ultra-lever-amount">${l.amount ? '−' + inr(l.amount) : ''}</span>
      </div>`).join('');
    const t = neg.targets || {};
    return `
      <div class="ultra-block">
        <div class="ultra-block-head"><span>🤝 Negotiation Intelligence</span></div>
        <div class="ultra-spec-list">
          ${levers || '<div class="ultra-empty">No verified levers for this offer yet.</div>'}
          ${(neg.unavailable_levers || []).length ? `<div class="ultra-muted">${neg.unavailable_levers.map(esc).join('<br/>')}</div>` : ''}
        </div>
        ${t.recommended_entry_price !== undefined ? `
          <div class="ultra-negot-targets">
            Recommended entry: <strong>${inr(t.recommended_entry_price)}</strong>
            <span class="ultra-divider">·</span> Walkaway: <strong>${inr(t.walkaway_price)}</strong>
          </div>` : ''}
      </div>`;
  }

  function renderSavingsAdvisorBlock(savings) {
    if (!savings) return '';
    const guaranteed = (savings.guaranteed_savings || []).map(s => `
      <div class="ultra-spec-row ultra-savings-row" style="background:rgba(34,197,94,0.06);border-radius:6px;padding:8px;margin-bottom:6px;">
        <div>
          <span class="ultra-chip ultra-chip-green" style="font-size:10px;margin-bottom:4px;display:inline-block;">UPFRONT GUARANTEED</span>
          <div style="font-weight:600;">${esc(s.action)}</div>
          <div class="ultra-muted" style="font-size:11px;">${esc(s.retailer)} · ${esc(s.eligibility_conditions || '')}</div>
        </div>
        <div style="text-align:right;">
          <div class="ultra-green" style="font-weight:700;font-size:14px;">−${inr(s.amount)}</div>
          ${s.last_checked_time ? `<div class="ultra-muted" style="font-size:10px;">checked ${esc(String(s.last_checked_time).slice(0, 10))}</div>` : ''}
        </div>
      </div>`).join('');

    const potential = (savings.potential_savings || []).map(s => `
      <div class="ultra-spec-row ultra-savings-row" style="background:rgba(168,85,247,0.06);border-radius:6px;padding:8px;margin-bottom:6px;">
        <div>
          <span class="ultra-chip ultra-chip-purple" style="font-size:10px;margin-bottom:4px;display:inline-block;background:rgba(168,85,247,0.15);color:#a855f7;">POTENTIAL BENEFIT</span>
          <div style="font-weight:600;">${esc(s.action)}</div>
          <div class="ultra-muted" style="font-size:11px;">${esc(s.retailer)} · ${esc(s.eligibility_conditions || '')}</div>
        </div>
        <div style="text-align:right;">
          <div style="font-weight:700;font-size:14px;color:#a855f7;">+${inr(s.amount)}</div>
          ${s.last_checked_time ? `<div class="ultra-muted" style="font-size:10px;">checked ${esc(String(s.last_checked_time).slice(0, 10))}</div>` : ''}
        </div>
      </div>`).join('');

    const sources = (savings.checked_sources || []).map(esc).join(', ');
    const hasItems = (savings.guaranteed_savings && savings.guaranteed_savings.length > 0) || (savings.potential_savings && savings.potential_savings.length > 0);

    return `
      <div class="ultra-block" id="ultra-savings-advisor-block">
        <div class="ultra-block-head">
          <span>💡 How Can I Pay Less?</span>
          ${statusChip(savings.status || (hasItems ? 'VERIFIED' : 'DATA_UNAVAILABLE'))}
        </div>
        <div class="ultra-cost-grid" style="margin-bottom:10px;">
          <div class="ultra-cost-cell">
            <div class="ultra-cost-label">Guaranteed Upfront Savings</div>
            <div class="ultra-cost-value ultra-green">${inr(savings.total_guaranteed_savings)}</div>
            <div class="ultra-muted">Instant price / coupon / card drop</div>
          </div>
          <div class="ultra-cost-cell">
            <div class="ultra-cost-label">Potential Future Rewards</div>
            <div class="ultra-cost-value" style="color:#a855f7;">${inr(savings.total_potential_savings)}</div>
            <div class="ultra-muted">Post-purchase cashback / points</div>
          </div>
        </div>
        <div class="ultra-savings-list">
          ${guaranteed}
          ${potential}
          ${!hasItems ? `<div class="ultra-muted" style="padding:6px 0;">${esc(savings.message || 'No verified savings opportunity was found in the sources checked.')}</div>` : ''}
        </div>
        ${sources ? `<div class="ultra-muted" style="margin-top:6px;font-size:11px;">Checked verified sources: ${sources}</div>` : ''}
      </div>`;
  }

  function renderAlternativesBlock(alts) {
    if (!alts) return '';
    const list = (alts.alternatives || []).map(a => `
      <div class="ultra-alt-card">
        <div class="ultra-alt-title">${esc(a.name)}</div>
        <div class="ultra-alt-meta">${inr(a.price)} · ${esc(a.store || 'Verified Retailer')}</div>
        <div class="ultra-alt-diff">${a.price_difference >= 0 ? '+' : ''}${inr(a.price_difference)} vs current · ${esc(a.match_status.replace(/_/g, ' '))}</div>
      </div>`).join('');
    if (!list) return '';
    return `
      <div class="ultra-block">
        <div class="ultra-block-head"><span>🧭 Same-Category Alternatives</span></div>
        <div class="ultra-alt-grid">${list}</div>
        <div class="ultra-muted">${esc(alts.explanation || '')}</div>
      </div>`;
  }

  function renderRecommendations(recommendations) {
    const list = (recommendations || []).map(r => `
      <div class="ultra-rec">
        <span class="ultra-chip ${r.confidence === 'HIGH' ? 'ultra-chip-green' : 'ultra-chip-amber'}">${esc(r.confidence)}</span>
        <div>
          <div class="ultra-rec-title">${esc(r.title)}</div>
          <div class="ultra-muted">${esc(r.detail)}</div>
        </div>
      </div>`).join('');
    if (!list) return '';
    return `<div class="ultra-block"><div class="ultra-block-head"><span>📋 Verification Brief</span></div>${list}</div>`;
  }

  function renderProfileBlock(profileSignal) {
    if (!profileSignal) return '';
    const boosts = (profileSignal.boosts || []).map(b => `
      <div class="ultra-profile-boost">
        <span class="ultra-chip ultra-chip-green">+${(b.amount * 100).toFixed(0)}%</span>
        <span>${esc(b.label)}</span>
      </div>`).join('');
    const warnings = (profileSignal.warnings || []).map(w => `
      <div class="ultra-profile-warn">
        <span class="ultra-chip ultra-chip-amber">⚠</span>
        <span>${esc(w.label)}</span>
      </div>`).join('');
    const prefs = profileSignal.profile_requirements || {};
    const prefList = Object.entries(prefs).map(([k, v]) => `
      <div class="ultra-spec-row">
        <span class="ultra-spec-label">${esc(k.replace(/_/g, ' '))}</span>
        <span class="ultra-spec-value">${esc(v)}</span>
        <span class="ultra-chip ultra-chip-neutral">FROM PROFILE</span>
      </div>`).join('');
    const enabled = profileSignal.personalization_enabled ? 'ENABLED' : 'DISABLED';
    return `
      <div class="ultra-block">
        <div class="ultra-block-head">
          <span>👤 Personal Buyer Profile</span>
          ${statusChip(enabled)}
        </div>
        <div class="ultra-profile-score">Personalization Score: <strong>${(profileSignal.personalization_score || 0).toFixed(3)}</strong></div>
        ${boosts ? `<div class="ultra-profile-section"><strong>Boosts:</strong>${boosts}</div>` : ''}
        ${warnings ? `<div class="ultra-profile-section"><strong>Warnings:</strong>${warnings}</div>` : ''}
        ${prefList ? `<div class="ultra-profile-section"><strong>Explicit Spec Preferences:</strong><div class="ultra-spec-list">${prefList}</div></div>` : ''}
        <div class="ultra-muted">Budget Sensitivity: ${esc(profileSignal.budget_sensitivity)} · Performance Priority: ${esc(profileSignal.performance_priority)}</div>
      </div>`;
  }

  function renderCartOptimizerBlock(cartOptimizer) {
    if (!cartOptimizer) return '';
    const chosen = (cartOptimizer.chosen_items || []).map(item => `
      <div class="ultra-cart-item">
        <div class="ultra-cart-item-name">${esc(item.name || item.product_id)}</div>
        <div class="ultra-cart-item-prices">
          <span>Listed: ${inr(item.listed_price)}</span>
          <span>Upfront: ${inr(item.upfront_payable)}</span>
          <span>Effective: ${inr(item.potential_effective_cost)}</span>
        </div>
      </div>`).join('');
    const excluded = (cartOptimizer.excluded_items || []).map(item => `
      <div class="ultra-cart-item excluded">
        <div class="ultra-cart-item-name">${esc(item.name || item.product_id)} (excluded)</div>
        <div class="ultra-cart-item-prices">
          <span>Upfront: ${inr(item.upfront_payable)}</span>
        </div>
      </div>`).join('');
    const notes = (cartOptimizer.optimization_notes || []).map(n => `<div class="ultra-muted">${esc(n)}</div>`).join('');
    return `
      <div class="ultra-block">
        <div class="ultra-block-head">
          <span>🛒 Cart Optimizer</span>
          <span class="ultra-chip ultra-chip-neutral">${esc(cartOptimizer.strategy || 'balanced').toUpperCase()}</span>
        </div>
        <div class="ultra-cart-summary">
          <div class="ultra-cost-cell">
            <div class="ultra-cost-label">Budget</div>
            <div class="ultra-cost-value">${inr(cartOptimizer.target_budget)}</div>
          </div>
          <div class="ultra-cost-cell">
            <div class="ultra-cost-label">Upfront Payable</div>
            <div class="ultra-cost-value">${inr(cartOptimizer.total_upfront_payable)}</div>
            <div class="ultra-muted">${cartOptimizer.budget_utilization !== null ? cartOptimizer.budget_utilization + '% used' : ''}</div>
          </div>
          <div class="ultra-cost-cell">
            <div class="ultra-cost-label">After Cashback</div>
            <div class="ultra-cost-value">${inr(cartOptimizer.potential_effective_cost)}</div>
          </div>
          <div class="ultra-cost-cell">
            <div class="ultra-cost-label">Items</div>
            <div class="ultra-cost-value">${cartOptimizer.packing_count || 0}</div>
          </div>
        </div>
        ${chosen ? `<div class="ultra-cart-section"><strong>Chosen:</strong>${chosen}</div>` : ''}
        ${excluded ? `<div class="ultra-cart-section"><strong>Excluded:</strong>${excluded}</div>` : ''}
        ${notes ? `<div class="ultra-cart-notes">${notes}</div>` : ''}
      </div>`;
  }

  // Assemble the full intelligence panel from a /product report payload.
  function renderIntelligence(intel, uid) {
    if (!intel || typeof intel !== 'object') return '';
    const product = intel.product || {};
    const offer = intel.selected_offer || {};
    const cfg = intel.configuration_verified || {};
    return `
      <div class="ultra-panel" id="ultra-panel-${esc(uid)}">
        <div class="ultra-panel-head">
          <div class="ultra-panel-title">ULTRA Buyer Intelligence</div>
          <div class="ultra-muted">${esc(product.name || 'Product')} · ${esc(offer.store || '')}</div>
        </div>
        ${renderEligibilityBlock(intel.eligibility_flags)}
        ${renderVerificationBlock(cfg, product)}
        ${renderCostBlock(intel.cost_intelligence)}
        ${renderSavingsAdvisorBlock(intel.savings_intel || intel.how_can_i_pay_less)}
        ${renderPolicyBlock(intel.policy_guard)}
        ${renderAlternativesBlock(intel.alternative_finder)}
        ${renderNegotiationBlock(intel.negotiation_intel)}
        ${renderProfileBlock(intel.buyer_profile_signal)}
        ${renderCartOptimizerBlock(intel.cart_optimizer)}
        ${renderRecommendations(intel.recommendations)}
      </div>`;
  }

  // Rendered inline inside each Ask DealFinder AI turn.
  function renderAskTurn(data, turnNumber) {
    if (!data || typeof data !== 'object') return '';
    if (!hasUltra()) {
      const hasProducts = (data.products && data.products.length > 0) || (data.alternatives && data.alternatives.length > 0);
      if (!hasProducts) return '';
      return `<div class="ultra-turn-slot">${lockCard('ultra_intelligence')}</div>`;
    }
    if (!data.ultra_intelligence || typeof data.ultra_intelligence !== 'object') return '';
    return `<div class="ultra-turn-slot">${renderIntelligence(data.ultra_intelligence, 'turn' + (turnNumber || 0))}</div>`;
  }

  // --- modal + live fetch ---------------------------------------------------
  function ensureModal() {
    let modal = document.getElementById('ultra-modal');
    if (modal) return modal;
    modal = document.createElement('div');
    modal.id = 'ultra-modal';
    modal.className = 'ultra-modal';
    modal.innerHTML = `
      <div class="ultra-modal-backdrop" onclick="window.UltraIntelligence.closeModal()"></div>
      <div class="ultra-modal-box">
        <div class="ultra-modal-top">
          <div class="ultra-modal-title">ULTRA Buyer Intelligence</div>
          <button type="button" class="ultra-modal-close" onclick="window.UltraIntelligence.closeModal()" aria-label="Close">✕</button>
        </div>
        <div id="ultra-modal-body" class="ultra-modal-body"></div>
      </div>`;
    document.body.appendChild(modal);
    return modal;
  }

  function closeModal() {
    const modal = document.getElementById('ultra-modal');
    if (modal) modal.style.display = 'none';
  }

  async function openProductPanel(productId, offerId, requirements) {
    const modal = ensureModal();
    const body = document.getElementById('ultra-modal-body');
    modal.style.display = 'flex';
    body.innerHTML = '<div class="ultra-loading">Verifying against persisted catalog data…</div>';

    if (!hasUltra()) {
      body.innerHTML = lockCard('ultra_intelligence') +
        '<div class="ultra-muted" style="margin-top:10px;">Sign in with the <strong>ULTRA</strong> demo account (ultra@gmail.com) to see this panel.</div>';
      return;
    }
    const token = authToken();
    if (!token) {
      body.innerHTML = '<div class="ultra-muted">Log in to continue.</div>';
      return;
    }
    const params = new URLSearchParams();
    if (offerId) params.set('offer_id', offerId);
    if (requirements) params.set('requirements', JSON.stringify(requirements));
    try {
      const resp = await fetch(`${getApiBase()}/ultra/intelligence/product/${encodeURIComponent(productId)}?${params.toString()}`, {
        headers: { 'Authorization': `Bearer ${token}` },
      });
      if (resp.status === 403) {
        body.innerHTML = lockCard('ultra_intelligence');
        return;
      }
      if (resp.status === 401) {
        body.innerHTML = '<div class="ultra-muted">Please log in to use Buyer Intelligence.</div>';
        return;
      }
      if (!resp.ok) {
        body.innerHTML = `<div class="ultra-muted">Verification request failed (HTTP ${resp.status}).</div>`;
        return;
      }
      const payload = await resp.json();
      body.innerHTML = renderIntelligence(payload, 'live');
    } catch (e) {
      body.innerHTML = `<div class="ultra-muted">Could not reach the verification service: ${esc(String(e && e.message || e))}</div>`;
    }
  }

  async function optimizeCart(items, targetBudget, strategy) {
    const resp = await fetch(`${getApiBase()}/ultra/cart/optimize`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': `Bearer ${authToken()}`,
      },
      body: JSON.stringify({ items, target_budget: targetBudget || null, strategy: strategy || 'balanced' }),
    });
    if (resp.status === 403) throw new Error('ultra/forbidden');
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    return resp.json();
  }

  async function fetchSavingsAdvice(productId, offerId) {
    if (!hasUltra()) return null;
    const token = authToken();
    if (!token) return null;
    const params = offerId ? `?offer_id=${encodeURIComponent(offerId)}` : '';
    try {
      const resp = await fetch(`${getApiBase()}/ultra/savings/${encodeURIComponent(productId)}${params}`, {
        headers: { 'Authorization': `Bearer ${token}` }
      });
      if (resp.ok) return await resp.json();
    } catch (_) {}
    return null;
  }

  // Exposed API
  const UltraIntelligence = {
    esc, inr, getPlan, hasUltra, authToken,
    lockCard, promptUpgrade,
    renderIntelligence, renderAskTurn, renderVerificationBlock,
    renderCostBlock, renderSavingsAdvisorBlock, renderPolicyBlock, renderNegotiationBlock,
    renderAlternativesBlock, renderEligibilityBlock, renderRecommendations,
    renderProfileBlock, renderCartOptimizerBlock,
    openProductPanel, optimizeCart, fetchSavingsAdvice, closeModal,
  };

  if (typeof window !== 'undefined') {
    window.UltraIntelligence = UltraIntelligence;
    window.ULTRA_LOCKED_PAYLOAD_HINT =
      '{ "error": "FORBIDDEN", "message": "Ultra subscription required to access Buyer Intelligence features.", "upgrade_url": "/pricing" }';
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { UltraIntelligence };
  }
})();