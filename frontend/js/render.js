/**
 * DealFinder Pure Render Helpers & Sanitization (Stage 0: Security S0.1)
 * Safe pure rendering without inline event handlers or XSS injection.
 */

export function escapeHTML(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;")
    .replace(/`/g, "&#96;");
}

export function safeHref(url) {
  if (!url || typeof url !== "string") return "#";
  const trimmed = url.trim();
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === "https:") {
      return trimmed;
    }
    return "#";
  } catch (e) {
    return "#";
  }
}

export function fmtINR(val) {
  if (val === null || val === undefined || isNaN(val)) return "₹--";
  return "₹" + Math.round(Number(val)).toLocaleString("en-IN");
}

export function renderDealCard(deal) {
  deal = deal || {};
  const title = deal.product_title || deal.title || "Verified Deal";
  const price = deal.current_price !== undefined ? deal.current_price : deal.price;
  const mrp = deal.mrp || (price ? price * 1.25 : null);
  const dispPct = deal.displayed_discount_pct !== undefined ? deal.displayed_discount_pct : (mrp && price ? Math.round(((mrp - price) / mrp) * 100) : 0);
  const verPct = deal.verified_discount_pct;
  const store = deal.store_name || deal.store || "Amazon";
  const rawUrl = deal.affiliate_url || deal.url || deal.store_url || "#";
  const cleanUrl = safeHref(rawUrl);
  const vKey = deal.variant_key || `${title}|${store}`;
  const prodId = deal.product_id || deal.id || vKey;
  const savings = deal.cheapest_elsewhere_savings;
  const altStore = deal.cheapest_elsewhere_store;

  const rawImg = deal.image_url || "https://images.unsplash.com/photo-1526170375885-4d8ecf77b99f?auto=format&fit=crop&w=400&q=80";
  const cleanImg = safeHref(rawImg);

  let verdictClass = "verdict-warming";
  let verdictLabel = "WARMING";
  let scoreText = "-- / 100";

  const rec = (deal.recommendation || "").toUpperCase();
  if (rec === "BUY" || rec === "BUY_NOW") {
    verdictClass = "verdict-buy";
    verdictLabel = "BUY NOW";
    scoreText = `${Math.round(deal.deal_score || 85)} / 100`;
  } else if (rec === "WAIT") {
    verdictClass = "verdict-wait";
    verdictLabel = "WAIT";
    scoreText = `${Math.round(deal.deal_score || 60)} / 100`;
  } else if (rec === "AVOID") {
    verdictClass = "verdict-avoid";
    verdictLabel = "AVOID";
    scoreText = `${Math.round(deal.deal_score || 35)} / 100`;
  }

  let dealBadgeClass = "badge-unverified";
  let dealBadgeText = "Unverified (no history yet)";
  if (deal.is_suspicious_discount || rec === "AVOID" || deal.discount_status === "SUSPICIOUS") {
    dealBadgeClass = "badge-suspicious";
    dealBadgeText = "Suspicious MRP";
  } else if (deal.discount_status === "VERIFIED_GENUINE" || (verPct !== null && verPct !== undefined && verPct > 0)) {
    dealBadgeClass = "badge-verified";
    dealBadgeText = "Verified Discount";
  }

  return `
    <div class="deal-card" data-vkey="${escapeHTML(vKey)}" data-product-id="${escapeHTML(prodId)}" data-price="${price !== undefined ? price : 0}">
      <div class="card-header-tags">
        <span class="discount-badge-red">-${dispPct}%</span>
        <span class="deal-auth-badge ${dealBadgeClass}">${escapeHTML(dealBadgeText)}</span>
        <span class="store-badge">🏪 ${escapeHTML(store)}</span>
      </div>

      <div class="card-img-wrap" data-action="product-click" data-pid="${escapeHTML(prodId)}" data-url="${escapeHTML(cleanUrl)}">
        <img src="${escapeHTML(cleanImg)}" alt="${escapeHTML(title)}" loading="lazy" class="deal-card-img" />
      </div>

      <h3 class="card-title" title="${escapeHTML(title)}" data-action="product-click" data-pid="${escapeHTML(prodId)}" data-url="${escapeHTML(cleanUrl)}">${escapeHTML(title)}</h3>

      <div class="card-price-row">
        <span class="card-price">${fmtINR(price)}</span>
        ${mrp ? `<span class="card-mrp">${fmtINR(mrp)}</span>` : ""}
        <span class="card-rating">★ 4.4</span>
      </div>

      <div class="card-verdict-row">
        <span class="score-text">Deal Score: ${scoreText}</span>
        <span class="verdict-pill ${verdictClass}">${verdictLabel}</span>
      </div>

      <div class="card-footer">
        <a href="${escapeHTML(cleanUrl)}" target="_blank" rel="noopener noreferrer" class="btn-buy-deal">
          Buy at ${escapeHTML(store)}
        </a>
        <button class="btn-icon-action" title="View Price History" data-action="open-history" data-vkey="${escapeHTML(vKey)}" data-title="${escapeHTML(title)}" data-price="${price || 0}" data-store="${escapeHTML(store)}">
          📈
        </button>
        <button class="btn-icon-action" title="Track Price Alerts" data-action="open-track" data-vkey="${escapeHTML(vKey)}" data-title="${escapeHTML(title)}" data-price="${price || 0}">
          🔔
        </button>
        <button class="btn-compare-action" data-action="toggle-compare" data-vkey="${escapeHTML(vKey)}" data-title="${escapeHTML(title)}" data-price="${price || 0}" data-store="${escapeHTML(store)}" data-image="${escapeHTML(cleanImg)}">
          + Compare
        </button>
      </div>
    </div>
  `;
}

export function renderSearchProductCard(product) {
  return renderDealCard(product);
}

// Global browser attachment for vanilla JS script usage
if (typeof window !== "undefined") {
  window.DealFinderRender = {
    escapeHTML,
    safeHref,
    fmtINR,
    renderDealCard,
    renderSearchProductCard,
  };
}
