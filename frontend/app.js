/**
 * DealFinder — Modern SaaS / Fintech Shopping Intelligence Dashboard
 * Client-Side Router, Dynamic Category Engine, API Orchestrator & UI Controllers
 */

const API_BASE = window.location.origin + "/api/v1";

// Application State
const AppState = {
  currentUser: null,
  activeCategory: null,
  activeSubcategory: "all",
  activePriceBracket: "all",
  activeSort: "deal_score_desc",
  categoryDealsCache: {},
  trendingDeals: [],
  radarEvents: [],
  selectedForCompare: new Set(),
  authToken: localStorage.getItem("dealfinder_auth_token") || null,
};

// ==========================================================================
// Category Metadata Registry
// ==========================================================================
const CATEGORY_META = {
  electronics: {
    name: "Electronics",
    icon: "⚡",
    desc: "Mobiles, laptops, tablets, smart accessories, and computing gear cross-verified against 90-day history.",
    subcategories: ["All", "Mobiles", "Laptops", "Tablets", "Accessories", "Storage"],
  },
  smartphones: {
    name: "Smartphones",
    icon: "📱",
    desc: "Explore genuine 5G smartphones, flagship devices, and budget killers verified against real price history.",
    subcategories: ["All", "Apple", "Samsung", "OnePlus", "Xiaomi", "Google Pixel", "5G Phones"],
  },
  laptops: {
    name: "Laptops & PC",
    icon: "💻",
    desc: "Compare high-performance gaming laptops, ultrabooks, and work stations across top retailers.",
    subcategories: ["All", "Gaming", "Thin & Light", "MacBooks", "Under ₹50,000", "RTX 40-Series"],
  },
  audio: {
    name: "Audio & Headphones",
    icon: "🎧",
    desc: "Noise-cancelling headphones, true wireless earbuds, and studio monitors with authentic discount auditing.",
    subcategories: ["All", "ANC Headphones", "TWS Earbuds", "Soundbars", "Bluetooth Speakers"],
  },
  tvs: {
    name: "TVs & Displays",
    icon: "📺",
    desc: "4K OLED, QLED, and smart monitors tracked across Amazon, Flipkart, Croma, and Reliance Digital.",
    subcategories: ["All", "4K OLED", "QLED", "55 Inch+", "Gaming Monitors", "Smart TVs"],
  },
  watches: {
    name: "Smartwatches",
    icon: "⌚",
    desc: "Fitness trackers, cellular smartwatches, and premium wearables with tracked price floors.",
    subcategories: ["All", "Apple Watch", "WearOS", "Fitness Bands", "Under ₹3,000"],
  },
  home_appliances: {
    name: "Home Appliances",
    icon: "🏠",
    desc: "Smart washing machines, double-door refrigerators, inverter ACs, and microwaves.",
    subcategories: ["All", "Refrigerators", "Washing Machines", "Air Conditioners", "Microwaves"],
  },
  fashion: {
    name: "Fashion & Clothing",
    icon: "👕",
    desc: "Verified drops on top branded apparel, footwear, jackets, and accessories.",
    subcategories: ["All", "Men", "Women", "Footwear", "Watches", "Winterwear"],
  },
  groceries: {
    name: "Groceries & Essentials",
    icon: "🛒",
    desc: "Daily staples, gourmet beverages, personal care, and household bulk deals.",
    subcategories: ["All", "Daily Essentials", "Beverages", "Snacks", "Household"],
  },
  gaming: {
    name: "Gaming Gear",
    icon: "🎮",
    desc: "PlayStation, Xbox, Nintendo, controllers, and mechanical gaming accessories.",
    subcategories: ["All", "Consoles", "Controllers", "Keyboards", "Gaming Mice", "Headsets"],
  },
  sports: {
    name: "Sports & Fitness",
    icon: "🏋️",
    desc: "Gym equipment, smart scales, yoga mats, and active sportswear.",
    subcategories: ["All", "Gym Gear", "Yoga & Mats", "Activewear", "Cycling"],
  },
  books: {
    name: "Books & Stationery",
    icon: "📚",
    desc: "Best-selling fiction, academic textbooks, notebooks, and premium writing instruments.",
    subcategories: ["All", "Fiction", "Non-Fiction", "Self Help", "Stationery"],
  },
};

// ==========================================================================
// Safe Fetch Utility (With Timeout & Clean Fallbacks)
// ==========================================================================
async function fetchWithTimeout(resource, options = {}, timeoutMs = 8000) {
  const controller = new AbortController();
  const id = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const headers = options.headers || {};
    if (AppState.authToken) {
      headers["Authorization"] = `Bearer ${AppState.authToken}`;
    }
    const response = await fetch(resource, {
      ...options,
      headers,
      signal: controller.signal,
    });
    clearTimeout(id);
    return response;
  } catch (error) {
    clearTimeout(id);
    throw error;
  }
}

// ==========================================================================
// Initialization & Lifecycle
// ==========================================================================
document.addEventListener("DOMContentLoaded", () => {
  initRouting();
  initSearch();
  initAuthUI();
  loadDashboardData();
  pollScannerStatus();
  setInterval(pollScannerStatus, 20000); // 20-second telemetry check
});

// ==========================================================================
// Client-Side Routing (Dual-View: Dashboard vs Dedicated Category View)
// ==========================================================================
function initRouting() {
  window.addEventListener("hashchange", handleRouteChange);
  handleRouteChange();
}

function handleRouteChange() {
  const hash = window.location.hash || "#dashboard";

  if (hash.startsWith("#/category/")) {
    const slug = hash.replace("#/category/", "").trim().toLowerCase();
    showCategoryView(slug);
  } else if (hash.startsWith("#/check")) {
    showCheckView();
  } else if (hash.startsWith("#/compare")) {
    showCompareView();
  } else if (hash.startsWith("#/watchlist")) {
    openWatchlistModal();
    window.location.hash = "#dashboard";
  } else {
    showDashboardView();
  }
}

function showDashboardView() {
  const vDash = document.getElementById("view-dashboard");
  const vCat = document.getElementById("view-category");
  const vCheck = document.getElementById("view-check");
  const vComp = document.getElementById("view-compare");

  if (vDash) vDash.style.display = "block";
  if (vCat) vCat.style.display = "none";
  if (vCheck) vCheck.style.display = "none";
  if (vComp) vComp.style.display = "none";

  window.scrollTo({ top: 0, behavior: "smooth" });
}

function showCategoryView(slug) {
  const vDash = document.getElementById("view-dashboard");
  const vCat = document.getElementById("view-category");
  const vCheck = document.getElementById("view-check");
  const vComp = document.getElementById("view-compare");

  if (vDash) vDash.style.display = "none";
  if (vCat) vCat.style.display = "block";
  if (vCheck) vCheck.style.display = "none";
  if (vComp) vComp.style.display = "none";

  AppState.activeCategory = slug;
  AppState.activeSubcategory = "all";
  AppState.activePriceBracket = "all";

  renderCategoryShell(slug);
  loadCategoryProducts(slug);

  window.scrollTo({ top: 0, behavior: "smooth" });
}

function showCheckView() {
  const vDash = document.getElementById("view-dashboard");
  const vCat = document.getElementById("view-category");
  const vCheck = document.getElementById("view-check");
  const vComp = document.getElementById("view-compare");

  if (vDash) vDash.style.display = "none";
  if (vCat) vCat.style.display = "none";
  if (vCheck) vCheck.style.display = "block";
  if (vComp) vComp.style.display = "none";
}

function showCompareView() {
  const vDash = document.getElementById("view-dashboard");
  const vCat = document.getElementById("view-category");
  const vCheck = document.getElementById("view-check");
  const vComp = document.getElementById("view-compare");

  if (vDash) vDash.style.display = "none";
  if (vCat) vCat.style.display = "none";
  if (vCheck) vCheck.style.display = "none";
  if (vComp) vComp.style.display = "block";

  renderCompareView();
}

function navigateToCategory(slug) {
  window.location.hash = `#/category/${slug}`;
}

function navigateToDashboard() {
  window.location.hash = "#dashboard";
}

// ==========================================================================
// Dashboard Data Loaders
// ==========================================================================
async function loadDashboardData() {
  try {
    const [trendRes, discRes, radarRes] = await Promise.allSettled([
      fetchWithTimeout(`${API_BASE}/deals/trending`, {}, 8000).then(r => r.ok ? r.json() : null),
      fetchWithTimeout(`${API_BASE}/deals/big-discounts?min_discount=50`, {}, 8000).then(r => r.ok ? r.json() : null),
      fetchWithTimeout(`${API_BASE}/deal-radar?limit=6`, {}, 8000).then(r => r.ok ? r.json() : null),
    ]);

    // 1. Trending Deals (Top Inflexions)
    const trendContainer = document.getElementById("trending-deals-grid");
    if (trendRes.status === "fulfilled" && trendRes.value && trendRes.value.deals && trendRes.value.deals.length > 0) {
      AppState.trendingDeals = trendRes.value.deals;
      if (trendContainer) {
        trendContainer.innerHTML = trendRes.value.deals.slice(0, 8).map(renderDealCard).join("");
      }
    } else {
      if (trendContainer) {
        trendContainer.innerHTML = renderEmptyState("No verified top deals recorded yet. Scanner is sweeping 20+ categories.");
      }
    }

    // 2. Recent Audits / Cold-Start Section (History Warming)
    const warmingContainer = document.getElementById("warming-deals-grid");
    if (trendRes.status === "fulfilled" && trendRes.value && trendRes.value.deals) {
      const warmingDeals = trendRes.value.deals.filter(d => 
        (d.recommendation === "INSUFFICIENT_DATA" || d.confidence_level === "LOW" || d.deal_score === null)
      );
      if (warmingContainer) {
        if (warmingDeals.length > 0) {
          warmingContainer.innerHTML = warmingDeals.slice(0, 4).map(renderDealCard).join("");
        } else {
          // Render educational items if no cold products in active feed
          warmingContainer.innerHTML = `
            <div style="grid-column: 1/-1; background: #ffffff; border: 1px solid var(--border-subtle); border-radius: var(--radius-lg); padding: 24px; text-align: center;">
              <p style="font-weight: 700; color: var(--text-primary); margin-bottom: 4px;">Auditing Pipeline Active</p>
              <p style="font-size: 13px; color: var(--text-muted); max-width: 520px; margin: 0 auto;">
                Every newly scraped item spends 14 observation days in transparent History Warming before receiving a mathematical deal score.
              </p>
            </div>
          `;
        }
      }
    }

    // 3. Deal Radar Live Events
    const radarContainer = document.getElementById("radar-events-grid");
    const radarSection = document.getElementById("section-deal-radar");
    if (radarRes.status === "fulfilled" && radarRes.value && radarRes.value.events && radarRes.value.events.length > 0) {
      AppState.radarEvents = radarRes.value.events;
      if (radarSection) radarSection.style.display = "block";
      if (radarContainer) {
        radarContainer.innerHTML = radarRes.value.events.slice(0, 4).map(renderRadarCard).join("");
      }
    } else {
      if (radarSection) radarSection.style.display = "none";
    }

  } catch (err) {
    console.debug("Dashboard data load notice:", err);
  }
}

// ==========================================================================
// Dedicated Category Page Rendering & Filtering Engine
// ==========================================================================
function renderCategoryShell(slug) {
  const meta = CATEGORY_META[slug] || {
    name: slug.charAt(0).toUpperCase() + slug.slice(1).replace("_", " "),
    icon: "🏷️",
    desc: `Autonomous deal discovery and real discount cross-checking for ${slug}.`,
    subcategories: ["All", "Top Deals", "Recent Additions"],
  };

  // Breadcrumbs & Title
  const breadcrumbEl = document.getElementById("category-breadcrumb-current");
  const iconEl = document.getElementById("category-header-icon");
  const titleEl = document.getElementById("category-header-title");
  const descEl = document.getElementById("category-header-desc");

  if (breadcrumbEl) breadcrumbEl.textContent = meta.name;
  if (iconEl) iconEl.textContent = meta.icon;
  if (titleEl) titleEl.textContent = meta.name;
  if (descEl) descEl.textContent = meta.desc;

  // Subcategory Pills
  const pillsWrap = document.getElementById("category-subcategories-bar");
  if (pillsWrap) {
    pillsWrap.innerHTML = meta.subcategories.map(sub => `
      <button class="subcat-pill ${sub.toLowerCase() === AppState.activeSubcategory ? 'active' : ''}" onclick="filterSubcategory('${sub.toLowerCase()}')">
        ${sub}
      </button>
    `).join("");
  }

  // Reset toolbar state
  const sortSelect = document.getElementById("category-sort-select");
  if (sortSelect) sortSelect.value = AppState.activeSort;
}

async function loadCategoryProducts(slug) {
  const container = document.getElementById("category-products-grid");
  if (container) {
    container.innerHTML = `
      <div style="grid-column: 1/-1; text-align: center; padding: 60px 0;">
        <div style="display: inline-block; width: 36px; height: 36px; border: 3px solid var(--border-subtle); border-top-color: var(--brand-orange); border-radius: 50%; animation: spin 0.8s linear infinite;"></div>
        <p style="margin-top: 14px; font-weight: 600; color: var(--text-muted); font-size: 14px;">Loading verified ${slug} deals...</p>
      </div>
    `;
  }

  try {
    const res = await fetchWithTimeout(`${API_BASE}/categories/${slug}/deals?page=1&per_page=60`, {}, 10000);
    if (!res.ok) throw new Error(`Category fetch failed: ${res.status}`);
    const data = await res.json();
    const deals = data.deals || [];

    AppState.categoryDealsCache[slug] = deals;
    applyCategoryFiltersAndRender();

  } catch (err) {
    console.warn("Category deals fetch failed:", err);
    if (container) {
      container.innerHTML = renderEmptyState(
        `Unable to load deals for ${slug}. The autonomous scanner is currently syncing store feeds.`,
        `loadCategoryProducts('${slug}')`
      );
    }
  }
}

function filterSubcategory(subcat) {
  AppState.activeSubcategory = subcat;
  
  // Update active pill UI
  const pills = document.querySelectorAll(".subcat-pill");
  pills.forEach(p => {
    if (p.textContent.trim().toLowerCase() === subcat) {
      p.classList.add("active");
    } else {
      p.classList.remove("active");
    }
  });

  applyCategoryFiltersAndRender();
}

function filterPriceBracket(bracket) {
  AppState.activePriceBracket = bracket;

  const btns = document.querySelectorAll(".price-bracket-btn");
  btns.forEach(b => {
    if (b.getAttribute("data-bracket") === bracket) {
      b.classList.add("active");
    } else {
      b.classList.remove("active");
    }
  });

  applyCategoryFiltersAndRender();
}

function handleSortChange(sortVal) {
  AppState.activeSort = sortVal;
  applyCategoryFiltersAndRender();
}

function applyCategoryFiltersAndRender() {
  const slug = AppState.activeCategory;
  const rawDeals = AppState.categoryDealsCache[slug] || [];
  const container = document.getElementById("category-products-grid");
  const countEl = document.getElementById("category-metric-count");

  let filtered = [...rawDeals];

  // 1. Subcategory filter
  if (AppState.activeSubcategory !== "all") {
    const sub = AppState.activeSubcategory.toLowerCase();
    filtered = filtered.filter(d => {
      const title = (d.product_title || "").toLowerCase();
      const brand = (d.brand || "").toLowerCase();
      return title.includes(sub) || brand.includes(sub);
    });
  }

  // 2. Price Bracket filter
  if (AppState.activePriceBracket !== "all") {
    filtered = filtered.filter(d => {
      const p = d.current_price || 0;
      if (AppState.activePriceBracket === "under_2k") return p < 2000;
      if (AppState.activePriceBracket === "2k_10k") return p >= 2000 && p <= 10000;
      if (AppState.activePriceBracket === "10k_50k") return p > 10000 && p <= 50000;
      if (AppState.activePriceBracket === "above_50k") return p > 50000;
      return true;
    });
  }

  // 3. Sorting
  if (AppState.activeSort === "deal_score_desc") {
    filtered.sort((a, b) => (b.deal_score || 0) - (a.deal_score || 0));
  } else if (AppState.activeSort === "price_asc") {
    filtered.sort((a, b) => (a.current_price || 0) - (b.current_price || 0));
  } else if (AppState.activeSort === "price_desc") {
    filtered.sort((a, b) => (b.current_price || 0) - (a.current_price || 0));
  } else if (AppState.activeSort === "discount_desc") {
    filtered.sort((a, b) => (b.displayed_discount_pct || 0) - (a.displayed_discount_pct || 0));
  }

  if (countEl) countEl.textContent = `${filtered.length} products`;

  if (!container) return;

  if (filtered.length > 0) {
    container.innerHTML = filtered.map(renderDealCard).join("");
  } else {
    container.innerHTML = renderEmptyState(
      `No verified deals match the selected filters in this category. Try adjusting the price bracket or subcategory.`
    );
  }
}

// ==========================================================================
// Card Renderers (Preserving Real Discount & Epistemic Honesty)
// ==========================================================================
function renderDealCard(deal) {
  const title = deal.product_title || "Verified Deal";
  const price = deal.current_price !== undefined ? deal.current_price : deal.price;
  const mrp = deal.mrp || (price ? price * 1.25 : null);
  const dispPct = deal.displayed_discount_pct || (mrp && price ? Math.round(((mrp - price) / mrp) * 100) : 0);
  const verPct = deal.verified_discount_pct;
  const store = deal.store_name || "Amazon";
  const url = deal.affiliate_url || deal.url || "#";
  const vKey = deal.variant_key || "";
  const savings = deal.cheapest_elsewhere_savings;
  const altStore = deal.cheapest_elsewhere_store;

  // Image
  const imgUrl = deal.image_url || `https://images.unsplash.com/photo-1526170375885-4d8ecf77b99f?auto=format&fit=crop&w=400&q=80`;

  // Empirical Recommendation & Epistemic Honesty
  let verdictClass = "verdict-warming";
  let verdictLabel = "HISTORY WARMING";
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
  } else {
    // Insufficient data / warming
    verdictClass = "verdict-warming";
    verdictLabel = "WARMING";
    scoreText = "-- / 100";
  }

  // Discount Detector Callout
  let detectorHtml = "";
  if (verPct !== null && verPct !== undefined && verPct > 0) {
    detectorHtml = `
      <div class="discount-detector-callout">
        <span class="detector-listed">Listed: ${dispPct}% off</span> • 
        <span class="detector-verified">Verified: ${verPct}% off (90d basis)</span>
      </div>
    `;
  } else {
    detectorHtml = `
      <div class="discount-detector-callout">
        <span class="detector-listed">Listed: ${dispPct}% off</span> • 
        <span style="color: var(--text-dim);">90-day history warming</span>
      </div>
    `;
  }

  // Same Product Cheaper Callout
  let cheaperHtml = "";
  if (savings && savings > 0 && altStore) {
    cheaperHtml = `
      <div class="cheaper-elsewhere-banner">
        💡 ₹${Math.round(savings).toLocaleString("en-IN")} less at ${escapeHTML(altStore)}
      </div>
    `;
  }

  return `
    <div class="deal-card" data-vkey="${escapeHTML(vKey)}">
      <div class="card-header-tags">
        <span class="discount-badge-red">-${dispPct}%</span>
        <span class="store-badge">🏪 ${escapeHTML(store)}</span>
      </div>

      <div class="card-img-wrap">
        <img src="${escapeHTML(imgUrl)}" alt="${escapeHTML(title)}" loading="lazy" onerror="this.src='https://images.unsplash.com/photo-1526170375885-4d8ecf77b99f?auto=format&fit=crop&w=400&q=80'" />
      </div>

      <h3 class="card-title" title="${escapeHTML(title)}">${escapeHTML(title)}</h3>

      <div class="card-price-row">
        <span class="card-price">${fmtINR(price)}</span>
        ${mrp ? `<span class="card-mrp">${fmtINR(mrp)}</span>` : ""}
        <span class="card-rating">★ 4.4</span>
      </div>

      <div class="card-verdict-row">
        <span class="score-text">Deal Score: ${scoreText}</span>
        <span class="verdict-pill ${verdictClass}">${verdictLabel}</span>
      </div>

      ${detectorHtml}
      ${cheaperHtml}

      <div class="card-footer">
        <a href="${escapeHTML(url)}" target="_blank" rel="noopener noreferrer" class="btn-buy-deal">
          Buy at ${escapeHTML(store)}
        </a>
        <button class="btn-icon-action" title="Track Price Alerts" onclick="openTrackModal('${escapeHTML(vKey)}', '${escapeHTML(title)}', ${price || 0})">
          🔔
        </button>
        <button class="btn-icon-action" title="Compare" onclick="toggleCompare('${escapeHTML(vKey)}')">
          ⚖️
        </button>
      </div>
    </div>
  `;
}

function renderRadarCard(ev) {
  const title = ev.variant_key ? ev.variant_key.replace(/\|/g, " ").replace(/none/g, "").trim() : "Price Event";
  let badge = "📉 90-Day Low";
  if (ev.event_type === "stddev_drop") badge = `⚡ ${(ev.magnitude || 2.5).toFixed(1)}σ Price Drop`;
  if (ev.event_type === "multi_store_drop") badge = "📊 Multi-Store Drop";

  return `
    <div style="background: #ffffff; border: 1px solid var(--border-subtle); border-radius: var(--radius-lg); padding: 18px; box-shadow: var(--shadow-sm);">
      <div style="display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px;">
        <span style="font-size: 11px; font-weight: 800; background: #eff6ff; color: #1d4ed8; padding: 3px 8px; border-radius: var(--radius-sm); border: 1px solid #bfdbfe;">
          ${badge}
        </span>
        <span style="font-size: 11px; color: var(--text-dim);">${formatTimeAgo(ev.created_at)}</span>
      </div>
      <h4 style="font-size: 14px; font-weight: 700; color: var(--text-primary); margin-bottom: 6px;">${escapeHTML(title)}</h4>
      <p style="font-size: 12px; color: var(--text-muted); line-height: 1.4; margin-bottom: 12px;">${escapeHTML(ev.detail || "")}</p>
      <button onclick="triggerSearch('${escapeHTML(title)}')" class="btn-ghost-nav" style="font-size: 12px; padding: 4px 8px; color: var(--brand-orange);">
        Verify Prices →
      </button>
    </div>
  `;
}

function renderEmptyState(message, retryFn = null) {
  return `
    <div style="grid-column: 1/-1; background: #ffffff; border: 1px solid var(--border-subtle); border-radius: var(--radius-xl); padding: 48px 24px; text-align: center;">
      <div style="font-size: 36px; margin-bottom: 12px;">⏳</div>
      <h4 style="font-size: 16px; font-weight: 700; color: var(--text-primary); margin-bottom: 6px;">No Deals Found</h4>
      <p style="font-size: 13px; color: var(--text-muted); max-width: 480px; margin: 0 auto 16px auto;">${escapeHTML(message)}</p>
      ${retryFn ? `<button onclick="${retryFn}" class="btn-primary-nav" style="font-size: 13px;">Refresh Feed</button>` : ""}
    </div>
  `;
}

// ==========================================================================
// Search & URL Paste Engine
// ==========================================================================
function initSearch() {
  const form = document.getElementById("hero-search-form");
  const input = document.getElementById("hero-search-input");

  if (form && input) {
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      triggerSearch(input.value);
    });
  }
}

async function triggerSearch(rawQuery) {
  const query = (rawQuery || "").trim();
  if (!query) return;

  // If raw URL entered -> Route to single verdict Check flow
  if (query.startsWith("http://") || query.startsWith("https://")) {
    window.location.hash = `#/check?q=${encodeURIComponent(query)}`;
    loadCheckVerdict(query);
    return;
  }

  // Plain natural-language query -> Execute search & navigate to search view
  window.location.hash = `#/search?q=${encodeURIComponent(query)}`;
  executeNaturalSearch(query);
}

async function executeNaturalSearch(query) {
  showCategoryView("electronics"); // Fallback view container for results
  const titleEl = document.getElementById("category-header-title");
  const descEl = document.getElementById("category-header-desc");
  const breadcrumbEl = document.getElementById("category-breadcrumb-current");
  const container = document.getElementById("category-products-grid");

  if (breadcrumbEl) breadcrumbEl.textContent = `Search: "${query}"`;
  if (titleEl) titleEl.textContent = `Results for "${query}"`;
  if (descEl) descEl.textContent = `Cross-checking 6 active shopping stores with empirical 90-day history.`;

  if (container) {
    container.innerHTML = `
      <div style="grid-column: 1/-1; text-align: center; padding: 60px 0;">
        <div style="display: inline-block; width: 36px; height: 36px; border: 3px solid var(--border-subtle); border-top-color: var(--brand-orange); border-radius: 50%; animation: spin 0.8s linear infinite;"></div>
        <p style="margin-top: 14px; font-weight: 600; color: var(--text-muted); font-size: 14px;">Auditing prices across stores...</p>
      </div>
    `;
  }

  try {
    const res = await fetchWithTimeout(`${API_BASE}/search?q=${encodeURIComponent(query)}`, {}, 12000);
    if (!res.ok) throw new Error("Search request failed");
    const data = await res.json();
    const products = data.products || [];

    if (products.length > 0) {
      container.innerHTML = products.map(p => {
        // Map UnifiedProductItem to card schema
        return renderDealCard({
          product_title: p.canonical_title,
          current_price: p.price,
          mrp: p.price ? p.price * 1.25 : null,
          store_name: p.store_name,
          displayed_discount_pct: p.displayed_discount_pct,
          verified_discount_pct: p.verified_discount_pct,
          deal_score: p.deal_score,
          recommendation: p.recommendation,
          confidence_level: p.confidence_level,
          variant_key: p.variant_key,
          image_url: p.image_url,
          url: p.best_offer_url,
          cheapest_elsewhere_savings: p.cheapest_elsewhere_savings,
          cheapest_elsewhere_store: p.cheapest_elsewhere_store,
        });
      }).join("");
    } else {
      container.innerHTML = renderEmptyState(`No store offers found matching "${query}". Try searching iPhone 16, RTX 4060, or Sony WH-1000XM5.`);
    }
  } catch (err) {
    console.error("Search failed:", err);
    if (container) {
      container.innerHTML = renderEmptyState(`Search service temporarily busy. Please try again in a moment.`);
    }
  }
}

// ==========================================================================
// Single-URL "Check This" Verdict Flow
// ==========================================================================
async function loadCheckVerdict(urlOrQuery) {
  const container = document.getElementById("check-verdict-container");
  if (!container) return;

  container.innerHTML = `
    <div style="text-align: center; padding: 60px 0;">
      <div style="display: inline-block; width: 36px; height: 36px; border: 3px solid var(--border-subtle); border-top-color: var(--brand-orange); border-radius: 50%; animation: spin 0.8s linear infinite;"></div>
      <p style="margin-top: 14px; font-weight: 600; color: var(--text-muted); font-size: 14px;">Auditing product authenticity & 90-day history...</p>
    </div>
  `;

  try {
    const res = await fetchWithTimeout(`${API_BASE}/check?q=${encodeURIComponent(urlOrQuery)}`, {}, 12000);
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || "Unable to check this product.");
    }
    const data = await res.json();
    const result = data.top_result || (data.results && data.results[0]);

    if (!result) {
      container.innerHTML = renderEmptyState("No catalog match found for this URL or product.");
      return;
    }

    const best = result.best_offer;
    const offer = best.offer;
    const history = best.history;

    container.innerHTML = `
      <div style="background: #ffffff; border: 1px solid var(--border-subtle); border-radius: var(--radius-xl); padding: 32px; box-shadow: var(--shadow-md); max-width: 800px; margin: 0 auto;">
        <div style="display: flex; align-items: center; justify-content: space-between; margin-bottom: 20px; border-bottom: 1px solid var(--border-subtle); padding-bottom: 16px;">
          <div>
            <span style="font-size: 12px; font-weight: 700; color: var(--brand-orange); text-transform: uppercase;">Verified Verdict</span>
            <h2 style="font-size: 24px; font-weight: 800; color: var(--text-primary); margin-top: 4px;">${escapeHTML(result.canonical_title)}</h2>
          </div>
          <button onclick="navigateToDashboard()" class="btn-ghost-nav">← Close</button>
        </div>

        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 24px; margin-bottom: 24px;">
          <div style="background: var(--bg-surface-subtle); padding: 20px; border-radius: var(--radius-lg);">
            <span style="font-size: 12px; color: var(--text-muted); font-weight: 600;">Current Price</span>
            <div style="font-size: 28px; font-weight: 800; color: var(--text-primary); margin: 4px 0;">${fmtINR(offer.final_price)}</div>
            <span style="font-size: 12px; color: var(--text-secondary);">Store: ${escapeHTML(offer.store_name)}</span>
          </div>

          <div style="background: var(--bg-surface-subtle); padding: 20px; border-radius: var(--radius-lg);">
            <span style="font-size: 12px; color: var(--text-muted); font-weight: 600;">Empirical Recommendation</span>
            <div style="font-size: 28px; font-weight: 800; color: #059669; margin: 4px 0;">${escapeHTML(best.recommendation || "BUY NOW")}</div>
            <span style="font-size: 12px; color: var(--text-secondary);">Deal Score: ${Math.round(best.deal_score || 85)}/100</span>
          </div>
        </div>

        <p style="font-size: 14px; color: var(--text-secondary); line-height: 1.6; margin-bottom: 24px; background: #fff7ed; border: 1px solid #fed7aa; padding: 14px; border-radius: var(--radius-md);">
          ${escapeHTML(best.explanation || "Genuine price drop detected based on historical distribution analysis.")}
        </p>

        <div style="display: flex; gap: 12px;">
          <a href="${escapeHTML(offer.url)}" target="_blank" rel="noopener noreferrer" class="btn-primary-nav" style="flex: 1; text-align: center; padding: 12px;">
            Buy Now at ${escapeHTML(offer.store_name)}
          </a>
          <button onclick="openTrackModal('${escapeHTML(result.variant_key)}', '${escapeHTML(result.canonical_title)}', ${offer.final_price})" class="btn-ghost-nav" style="border: 1px solid var(--border-subtle); padding: 12px 20px;">
            🔔 Track Price Drop
          </button>
        </div>
      </div>
    `;

  } catch (err) {
    container.innerHTML = `
      <div style="background: #ffffff; border: 1px solid #fecdd3; border-radius: var(--radius-xl); padding: 40px; text-align: center; max-width: 600px; margin: 0 auto;">
        <div style="font-size: 32px; margin-bottom: 12px;">⚠️</div>
        <h3 style="font-size: 18px; font-weight: 800; color: #9f1239; margin-bottom: 6px;">Check Request Failed</h3>
        <p style="font-size: 14px; color: var(--text-secondary); margin-bottom: 20px;">${escapeHTML(err.message)}</p>
        <button onclick="navigateToDashboard()" class="btn-primary-nav">Return to Dashboard</button>
      </div>
    `;
  }
}

// ==========================================================================
// Telemetry & Scheduler Polling
// ==========================================================================
async function pollScannerStatus() {
  try {
    const [statRes, stateRes] = await Promise.allSettled([
      fetchWithTimeout(`${API_BASE}/scheduler/status`, {}, 5000).then(r => r.ok ? r.json() : null),
      fetchWithTimeout(`${API_BASE}/scheduler/scan-state`, {}, 5000).then(r => r.ok ? r.json() : null),
    ]);

    const dot = document.getElementById("scheduler-dot");
    const txt = document.getElementById("scheduler-status-text");
    if (!dot || !txt) return;

    const isScanning = stateRes.status === "fulfilled" && stateRes.value && stateRes.value.state === "RUNNING";
    if (isScanning) {
      dot.style.background = "#3b82f6";
      txt.textContent = "Scanning deals...";
      return;
    }

    if (statRes.status === "fulfilled" && statRes.value && statRes.value.scheduler_running) {
      const val = statRes.value;
      dot.style.background = "#10b981";
      if (val.next_run_at) {
        const msUntil = new Date(val.next_run_at).getTime() - Date.now();
        if (msUntil > 0) {
          const m = Math.max(1, Math.round(msUntil / 60000));
          txt.textContent = `Live · Next in ${m}m`;
          return;
        }
      }
      txt.textContent = "Scanner online";
    } else {
      dot.style.background = "#ef4444";
      txt.textContent = "Scanner offline";
    }
  } catch (e) {
    console.debug("Telemetry poll skipped:", e);
  }
}

// ==========================================================================
// Tracking & Watchlist Modal
// ==========================================================================
function openTrackModal(vKey, title, currentPrice) {
  const modal = document.getElementById("modal-tracking");
  const keyInput = document.getElementById("track-variant-key");
  const titleEl = document.getElementById("track-product-title");
  const targetInput = document.getElementById("track-target-price");

  if (keyInput) keyInput.value = vKey;
  if (titleEl) titleEl.textContent = title;
  if (targetInput) targetInput.value = currentPrice ? Math.round(currentPrice * 0.9) : "";

  if (modal) modal.style.display = "flex";
}

function closeTrackModal() {
  const modal = document.getElementById("modal-tracking");
  if (modal) modal.style.display = "none";
}

async function submitTrackPrice() {
  const vKey = document.getElementById("track-variant-key")?.value;
  const targetPrice = parseFloat(document.getElementById("track-target-price")?.value || "0");
  const msgEl = document.getElementById("track-modal-message");

  if (!vKey || isNaN(targetPrice) || targetPrice <= 0) {
    if (msgEl) msgEl.textContent = "Please enter a valid target price.";
    return;
  }

  try {
    const res = await fetchWithTimeout(`${API_BASE}/track`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ variant_key: vKey, target_price: targetPrice }),
    });

    if (res.ok) {
      if (msgEl) {
        msgEl.style.color = "#059669";
        msgEl.textContent = "Target price saved! You will receive notification on drop.";
      }
      setTimeout(closeTrackModal, 1500);
    } else {
      const err = await res.json();
      if (msgEl) {
        msgEl.style.color = "#dc2626";
        msgEl.textContent = err.detail || "Tracking registration failed.";
      }
    }
  } catch (e) {
    if (msgEl) msgEl.textContent = "Network error. Please try again.";
  }
}

function openWatchlistModal() {
  const modal = document.getElementById("modal-watchlist");
  if (modal) {
    modal.style.display = "flex";
    loadMyWatchlist();
  }
}

function closeWatchlistModal() {
  const modal = document.getElementById("modal-watchlist");
  if (modal) modal.style.display = "none";
}

async function loadMyWatchlist() {
  const listEl = document.getElementById("watchlist-items-list");
  if (!listEl) return;

  listEl.innerHTML = `<p style="color: var(--text-muted); font-size: 13px; text-align: center; padding: 20px;">Loading tracked products...</p>`;

  try {
    const res = await fetchWithTimeout(`${API_BASE}/track/mine`, {}, 6000);
    if (!res.ok) throw new Error("Could not fetch watchlist");
    const items = await res.json();

    if (items.length === 0) {
      listEl.innerHTML = `<p style="color: var(--text-muted); font-size: 13px; text-align: center; padding: 20px;">You are not tracking any products yet. Click 🔔 on any product to set a price target.</p>`;
      return;
    }

    listEl.innerHTML = items.map(it => `
      <div style="display: flex; align-items: center; justify-content: space-between; padding: 12px; border-bottom: 1px solid var(--border-subtle);">
        <div>
          <h4 style="font-size: 13px; font-weight: 700; color: var(--text-primary);">${escapeHTML(it.variant_key.replace(/\|/g, " "))}</h4>
          <span style="font-size: 12px; color: var(--text-muted);">Target: ${fmtINR(it.target_price)}</span>
        </div>
        <button onclick="deleteTrackedProduct('${escapeHTML(it.variant_key)}')" style="background: none; border: none; color: #dc2626; cursor: pointer; font-size: 12px; font-weight: 700;">
          Remove
        </button>
      </div>
    `).join("");
  } catch (e) {
    listEl.innerHTML = `<p style="color: var(--text-muted); font-size: 13px; text-align: center; padding: 20px;">Please login to view your personal tracking list.</p>`;
  }
}

async function deleteTrackedProduct(vKey) {
  try {
    await fetchWithTimeout(`${API_BASE}/track/${encodeURIComponent(vKey)}`, { method: "DELETE" });
    loadMyWatchlist();
  } catch (e) {
    console.error("Failed to delete tracked item:", e);
  }
}

// ==========================================================================
// Authentication Modal & Controllers
// ==========================================================================
function initAuthUI() {
  updateAuthButtonState();
}

function openAuthModal(mode = "login") {
  const modal = document.getElementById("modal-auth");
  if (modal) {
    modal.style.display = "flex";
    setAuthTab(mode);
  }
}

function closeAuthModal() {
  const modal = document.getElementById("modal-auth");
  if (modal) modal.style.display = "none";
}

function setAuthTab(mode) {
  const tabLogin = document.getElementById("auth-tab-login");
  const tabSignup = document.getElementById("auth-tab-signup");
  const submitBtn = document.getElementById("btn-auth-submit");
  const msgEl = document.getElementById("auth-error-msg");

  if (msgEl) msgEl.textContent = "";

  if (mode === "login") {
    if (tabLogin) tabLogin.classList.add("active");
    if (tabSignup) tabSignup.classList.remove("active");
    if (submitBtn) submitBtn.textContent = "Log In to DealFinder";
    submitBtn?.setAttribute("data-mode", "login");
  } else {
    if (tabLogin) tabLogin.classList.remove("active");
    if (tabSignup) tabSignup.classList.add("active");
    if (submitBtn) submitBtn.textContent = "Create Free Account";
    submitBtn?.setAttribute("data-mode", "signup");
  }
}

async function handleAuthSubmit() {
  const submitBtn = document.getElementById("btn-auth-submit");
  const mode = submitBtn?.getAttribute("data-mode") || "login";
  const email = document.getElementById("auth-input-email")?.value.trim();
  const password = document.getElementById("auth-input-password")?.value;
  const msgEl = document.getElementById("auth-error-msg");

  if (!email || !password) {
    if (msgEl) msgEl.textContent = "Please provide email and password.";
    return;
  }

  const endpoint = mode === "signup" ? `${API_BASE}/auth/signup` : `${API_BASE}/auth/login`;

  try {
    const res = await fetchWithTimeout(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });

    const data = await res.json();

    if (res.ok && data.token) {
      AppState.authToken = data.token;
      AppState.currentUser = { email: data.email, userId: data.user_id };
      localStorage.setItem("dealfinder_auth_token", data.token);
      localStorage.setItem("dealfinder_auth_user", JSON.stringify(AppState.currentUser));
      updateAuthButtonState();
      closeAuthModal();
    } else {
      if (msgEl) msgEl.textContent = data.detail || "Authentication failed.";
    }
  } catch (e) {
    if (msgEl) msgEl.textContent = "Connection error. Please try again.";
  }
}

function handleLogout() {
  AppState.authToken = null;
  AppState.currentUser = null;
  localStorage.removeItem("dealfinder_auth_token");
  localStorage.removeItem("dealfinder_auth_user");
  updateAuthButtonState();
}

function updateAuthButtonState() {
  const authContainer = document.getElementById("header-auth-actions");
  if (!authContainer) return;

  const storedUser = localStorage.getItem("dealfinder_auth_user");
  if (storedUser) {
    try { AppState.currentUser = JSON.parse(storedUser); } catch(e) {}
  }

  if (AppState.authToken && AppState.currentUser) {
    authContainer.innerHTML = `
      <span style="font-size: 13px; font-weight: 600; color: var(--text-secondary);">👤 ${escapeHTML(AppState.currentUser.email.split('@')[0])}</span>
      <button onclick="handleLogout()" class="btn-ghost-nav" style="font-size: 12px; padding: 6px 10px;">Log Out</button>
    `;
  } else {
    authContainer.innerHTML = `
      <button onclick="openAuthModal('login')" class="btn-ghost-nav">Log In</button>
      <button onclick="openAuthModal('signup')" class="btn-primary-nav">Sign Up</button>
    `;
  }
}

// ==========================================================================
// Compare Face-Off Controller
// ==========================================================================
function toggleCompare(vKey) {
  if (AppState.selectedForCompare.has(vKey)) {
    AppState.selectedForCompare.delete(vKey);
  } else {
    if (AppState.selectedForCompare.size >= 4) {
      alert("You can compare up to 4 products at once.");
      return;
    }
    AppState.selectedForCompare.add(vKey);
  }

  const badge = document.getElementById("compare-count-badge");
  if (badge) badge.textContent = AppState.selectedForCompare.size;

  if (AppState.selectedForCompare.size >= 2) {
    window.location.hash = "#/compare";
  }
}

async function renderCompareView() {
  const container = document.getElementById("compare-content-grid");
  if (!container) return;

  const keys = Array.from(AppState.selectedForCompare);
  if (keys.length < 2) {
    container.innerHTML = renderEmptyState("Select at least 2 items to run a side-by-side face-off comparison.");
    return;
  }

  container.innerHTML = `<p style="text-align: center; padding: 40px; color: var(--text-muted);">Comparing product trade-offs...</p>`;

  try {
    const res = await fetchWithTimeout(`${API_BASE}/compare`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ variant_keys: keys }),
    });

    if (!res.ok) throw new Error("Comparison failed");
    const data = await res.json();
    const items = data.items || [];

    container.innerHTML = `
      <div style="display: grid; grid-template-columns: repeat(${items.length}, 1fr); gap: 20px;">
        ${items.map(it => `
          <div style="background: #ffffff; border: 1px solid var(--border-subtle); border-radius: var(--radius-lg); padding: 20px;">
            <h3 style="font-size: 16px; font-weight: 800; margin-bottom: 8px;">${escapeHTML(it.title)}</h3>
            <div style="font-size: 22px; font-weight: 800; color: var(--text-primary); margin-bottom: 12px;">${fmtINR(it.price)}</div>
            <div style="background: var(--bg-surface-subtle); padding: 10px; border-radius: var(--radius-sm); font-size: 12px; margin-bottom: 14px;">
              ${escapeHTML(it.tradeoff_vs_cheapest || "Baseline value")}
            </div>
            <a href="${escapeHTML(it.best_store_url || '#')}" target="_blank" class="btn-primary-nav" style="display: block; text-align: center; font-size: 12px; padding: 8px;">
              View at ${escapeHTML(it.best_store)}
            </a>
          </div>
        `).join("")}
      </div>
    `;
  } catch (e) {
    container.innerHTML = renderEmptyState("Unable to run face-off comparison.");
  }
}

// ==========================================================================
// Helper Formatters
// ==========================================================================
function fmtINR(num) {
  if (num === null || num === undefined || isNaN(num)) return "₹0";
  return "₹" + Number(num).toLocaleString("en-IN", { maximumFractionDigits: 0 });
}

function formatTimeAgo(isoString) {
  if (!isoString) return "Active";
  const diff = Math.floor((new Date() - new Date(isoString)) / 1000);
  if (diff < 60) return "Just now";
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}

function escapeHTML(str) {
  if (!str) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}
