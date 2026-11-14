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

export function safeHttpUrl(url) {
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

export const safeHref = safeHttpUrl;

export function getCategoryIcon(category, title) {
  const cat = (category || "").toLowerCase();
  const t = (title || "").toLowerCase();
  if (cat.includes("laptop") || t.includes("laptop") || t.includes("macbook") || t.includes("thinkpad")) return "💻";
  if (cat.includes("smartphone") || cat.includes("mobile") || cat.includes("phone") || t.includes("iphone") || t.includes("galaxy") || t.includes("oneplus")) return "📱";
  if (cat.includes("audio") || cat.includes("headphone") || cat.includes("earphone") || t.includes("earbuds") || t.includes("rockerz") || t.includes("anc") || t.includes("speaker")) return "🎧";
  if (cat.includes("tv") || t.includes("television") || t.includes("fire tv") || t.includes("smart tv")) return "📺";
  if (cat.includes("furniture") || t.includes("tv entertainment unit") || t.includes("table") || t.includes("chair") || t.includes("cabinet") || t.includes("wood")) return "🛋️";
  if (cat.includes("fashion") || cat.includes("clothing") || cat.includes("apparel") || t.includes("shirt") || t.includes("t-shirt") || t.includes("dress") || t.includes("jeans") || t.includes("garment")) return "👕";
  if (cat.includes("footwear") || cat.includes("shoes") || t.includes("sneaker") || t.includes("shoes")) return "👟";
  if (cat.includes("kitchen") || cat.includes("home_appliances") || t.includes("mixer") || t.includes("blender") || t.includes("grinder") || t.includes("cooker") || t.includes("washing machine")) return "🍳";
  if (cat.includes("beauty") || cat.includes("personal_care") || t.includes("lotion") || t.includes("serum") || t.includes("cream")) return "🧴";
  if (cat.includes("gaming") || t.includes("playstation") || t.includes("xbox") || t.includes("nintendo") || t.includes("controller")) return "🎮";
  if (cat.includes("accessories") || t.includes("sleeve") || t.includes("cover") || t.includes("case") || t.includes("bag")) return "🎒";
  return "📦";
}

export function createPlaceholderSvgUri(category = "", title = "") {
  const icon = getCategoryIcon(category, title);
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300" viewBox="0 0 300 300" fill="none">
    <rect width="300" height="300" fill="#f8fafc" rx="8"/>
    <rect x="16" y="16" width="268" height="268" rx="8" fill="#f1f5f9" stroke="#cbd5e1" stroke-width="2" stroke-dasharray="6 6"/>
    <text x="150" y="135" font-size="52" text-anchor="middle" dominant-baseline="middle" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif">${icon}</text>
    <text x="150" y="195" font-size="13" font-weight="600" fill="#64748b" text-anchor="middle" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif">Image Unavailable</text>
  </svg>`;
  return "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg.trim());
}

export function safeImageUrl(url, category = "", title = "") {
  if (!url || typeof url !== "string") {
    return createPlaceholderSvgUri(category, title);
  }
  let trimmed = url.trim();
  if (!trimmed || trimmed === "#" || trimmed.toLowerCase() === "null" || trimmed.toLowerCase() === "undefined") {
    return createPlaceholderSvgUri(category, title);
  }
  // Strip quotes and escaped slashes
  trimmed = trimmed.replace(/^["']|["']$/g, "").replace(/\\\//g, "/");

  // Upgrade protocol-relative and http URLs
  if (trimmed.startsWith("//")) {
    trimmed = "https:" + trimmed;
  } else if (trimmed.startsWith("http://")) {
    trimmed = "https://" + trimmed.slice(7);
  }

  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      return trimmed;
    }
    if (parsed.protocol === "data:" && trimmed.startsWith("data:image/svg+xml")) {
      return trimmed;
    }
    return createPlaceholderSvgUri(category, title);
  } catch (_) {
    return createPlaceholderSvgUri(category, title);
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
  const mrp = (deal.mrp && deal.mrp > price) ? deal.mrp : null;
  const dispPct = (deal.displayed_discount_pct !== undefined && deal.displayed_discount_pct !== null)
    ? deal.displayed_discount_pct
    : (mrp && price ? Math.round(((mrp - price) / mrp) * 100) : null);
  const verPct = deal.verified_discount_pct;
  const store = deal.store_name || deal.store || "Amazon";
  const rawUrl = deal.affiliate_url || deal.url || deal.store_url || "#";
  const cleanUrl = safeHttpUrl(rawUrl);
  const vKey = deal.variant_key || `${title}|${store}`;
  const prodId = deal.product_id || deal.id || vKey;
  const savings = deal.cheapest_elsewhere_savings;
  const altStore = deal.cheapest_elsewhere_store;

  const cleanImg = safeImageUrl(deal.image_url, deal.category, title);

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
  let dealBadgeText = "Price history building";
  const discStatus = (deal.discount_status || "").toLowerCase();
  const hasVerification = Boolean(
    deal.is_verified_deal ||
    discStatus === "verified_genuine" ||
    discStatus === "real_drop" ||
    discStatus === "genuine_clearance" ||
    (verPct !== null && verPct !== undefined && verPct > 0)
  );

  if (deal.is_suspicious_discount || rec === "AVOID" || discStatus === "inflated_mrp" || discStatus === "suspicious") {
    dealBadgeClass = "badge-suspicious";
    dealBadgeText = "Suspicious MRP";
  } else if (hasVerification) {
    dealBadgeClass = "badge-verified";
    dealBadgeText = "Authenticated Deal";
  } else if (discStatus === "stable") {
    dealBadgeClass = "badge-stable";
    dealBadgeText = "Typical Price";
  } else {
    dealBadgeClass = "badge-unverified";
    dealBadgeText = "Price history building";
  }

  const ratingVal = (deal.rating !== undefined && deal.rating !== null) ? deal.rating : ((deal.product_rating !== undefined && deal.product_rating !== null) ? deal.product_rating : null);
  const ratingHtml = ratingVal ? `<span class="card-rating">★ ${Number(ratingVal).toFixed(1)}${deal.review_count ? ` (${Number(deal.review_count).toLocaleString()})` : ""}</span>` : "";

  let shippingBadgeHtml = "";
  if (deal.shipping_status === "free" || deal.shipping_cost === 0) {
    shippingBadgeHtml = `<span class="shipping-badge" style="font-size: 11px; color: #10b981; margin-left: 6px;">Free Delivery</span>`;
  } else if (deal.shipping_cost && deal.shipping_cost > 0) {
    shippingBadgeHtml = `<span class="shipping-badge" style="font-size: 11px; color: #64748b; margin-left: 6px;">+${fmtINR(deal.shipping_cost)} shipping</span>`;
  }

  let discountBadgeHtml = "";
  if (verPct !== null && verPct !== undefined && verPct > 0) {
    discountBadgeHtml += `<span class="discount-badge-verified" style="background:#059669; color:#fff; font-size:11px; font-weight:600; padding:2px 6px; border-radius:4px; margin-right:4px;">✓ -${verPct}% verified</span>`;
  }
  if (dispPct && dispPct > 0) {
    const label = (verPct && verPct > 0) ? `-${dispPct}% claimed` : `-${dispPct}%`;
    discountBadgeHtml += `<span class="discount-badge-red">${label}</span>`;
  }

  return `
    <div class="deal-card" data-vkey="${escapeHTML(vKey)}" data-product-id="${escapeHTML(prodId)}" data-price="${price !== undefined ? price : 0}">
      <div class="card-header-tags">
        ${discountBadgeHtml}
        <span class="deal-auth-badge ${dealBadgeClass}">${escapeHTML(dealBadgeText)}</span>
        <span class="store-badge">🏪 ${escapeHTML(store)}</span>
      </div>

      <div class="card-img-wrap" data-action="product-click" data-pid="${escapeHTML(prodId)}" data-url="${escapeHTML(cleanUrl)}">
        <img src="${escapeHTML(cleanImg)}" alt="${escapeHTML(title)}" loading="lazy" class="deal-card-img" referrerpolicy="no-referrer" data-category="${escapeHTML(deal.category || '')}" data-title="${escapeHTML(title)}" />
      </div>

      <h3 class="card-title" title="${escapeHTML(title)}" data-action="product-click" data-pid="${escapeHTML(prodId)}" data-url="${escapeHTML(cleanUrl)}">${escapeHTML(title)}</h3>

      <div class="card-price-row">
        <span class="card-price">${fmtINR(price)}</span>
        ${mrp ? `<span class="card-mrp">${fmtINR(mrp)}</span>` : ""}
        ${shippingBadgeHtml}
        ${ratingHtml}
      </div>

      <div class="card-store-line" style="font-size: 12px; color: var(--text-muted); margin: 4px 0 8px 0;">
        <span>Available at <strong style="color: var(--text-primary); font-weight: 700;">${escapeHTML(store)}</strong> for <strong style="color: #059669; font-weight: 800;">${fmtINR(price)}</strong></span>
      </div>

      <button type="button" class="btn-card-inspect-stability" data-action="product-click" data-pid="${escapeHTML(prodId)}" style="width: 100%; font-size: 11.5px; font-weight: 700; color: #2563eb; background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 6px; padding: 6px 10px; cursor: pointer; margin-bottom: 10px; display: flex; align-items: center; justify-content: center; gap: 4px;">
        📊 Audited Price Stability & Details →
      </button>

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
    safeHttpUrl,
    safeImageUrl,
    createPlaceholderSvgUri,
    getCategoryIcon,
    fmtINR,
    renderDealCard,
    renderSearchProductCard,
  };
}

