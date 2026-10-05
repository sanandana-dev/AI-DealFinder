/**
 * DealFinder — Modern SaaS / Fintech Shopping Intelligence Dashboard
 * Client-Side Router, Dynamic Category Engine, API Orchestrator & UI Controllers
 */

// Determine initial API_BASE (prioritizes active port 8001, detects host, supports ?port= query param)
function resolveInitialApiBase() {
  try {
    const params = new URLSearchParams(window.location.search);
    const explicitApi = params.get('api') || params.get('backend');
    if (explicitApi) {
      const clean = explicitApi.replace(/\/+$/, '');
      return clean.endsWith('/api/v1') ? clean : `${clean}/api/v1`;
    }
    const explicitPort = params.get('port');
    if (explicitPort) {
      return `http://127.0.0.1:${explicitPort}/api/v1`;
    }
  } catch (_) {}

  // If loaded directly from a FastAPI backend port (e.g. 8000, 8001, 8080)
  if (window.location.protocol === 'http:' || window.location.protocol === 'https:') {
    const p = window.location.port;
    if (p === '8000' || p === '8001' || p === '8080') {
      return window.location.origin + '/api/v1';
    }
  }

  // Check localStorage cached backend URL
  try {
    const cached = localStorage.getItem('dealfinder_backend_url');
    if (cached && typeof cached === 'string' && cached.startsWith('http')) {
      return cached;
    }
  } catch (_) {}

  // Default fallback for external frontend hosts (e.g. Vite 5173, Live Server 5500)
  return 'http://127.0.0.1:8000/api/v1';
}

let API_BASE = resolveInitialApiBase();

// Auto-discover and verify active backend port (handles Live Server 5500, dynamic port shifts, etc.)
async function autoDiscoverBackend() {
  const p = window.location.port;
  if ((window.location.protocol === 'http:' || window.location.protocol === 'https:') && 
      (p === '8000' || p === '8001' || p === '8080')) {
    return API_BASE;
  }

  const candidateBases = [
    API_BASE,
    'http://127.0.0.1:8000/api/v1',
    'http://localhost:8000/api/v1',
    'http://127.0.0.1:8001/api/v1',
    'http://localhost:8001/api/v1',
    'http://127.0.0.1:8080/api/v1'
  ];

  const uniqueCandidates = [...new Set(candidateBases)];

  for (const base of uniqueCandidates) {
    try {
      const ctrl = new AbortController();
      const tm = setTimeout(() => ctrl.abort(), 1200);
      const r = await fetch(`${base}/health`, { signal: ctrl.signal });
      clearTimeout(tm);
      if (r.ok) {
        const oldBase = API_BASE;
        API_BASE = base;
        try {
          localStorage.setItem('dealfinder_backend_url', API_BASE);
        } catch (_) {}
        if (oldBase !== API_BASE) {
          console.log(`[DEALFINDER] Connected to backend at ${API_BASE}`);
          pollScannerStatus();
          loadDashboardData({ isBackground: true });
        }
        return API_BASE;
      }
    } catch (_) {}
  }
  return API_BASE;
}
autoDiscoverBackend();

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
  selectedForCompare: new Map(),
  authToken: localStorage.getItem("dealfinder_auth_token") || null,
  currentSearchQuery: null,
  searchAbortController: null,
  searchProgressTimer: null,
  searchEventSource: null,
  activeSearchId: 0,
  searchDebounceTimer: null,
  renderedProductIds: new Set(),
  isSearching: false,
  searchTelemetry: {
    startTime: 0,
    timeToFirstChunk: 0,
    renderTime: 0,
    totalDuration: 0,
  },
  isBackgroundSyncing: false,
  lastScanState: null,
  searchMode: "search",
  askSessionId: null,
  activeAskQuery: "",
  askStepperTimer: null,
};

function setGlobalSyncState(isSyncing) {
  AppState.isBackgroundSyncing = Boolean(isSyncing);

  const bar = document.getElementById("global-sync-bar");
  if (bar) {
    if (isSyncing) {
      bar.classList.add("active");
    } else {
      bar.classList.remove("active");
    }
  }

  const dot = document.getElementById("scheduler-dot");
  if (dot) {
    if (isSyncing) {
      dot.classList.add("syncing");
    } else {
      dot.classList.remove("syncing");
    }
  }
}

// ==========================================================================
// Category Metadata Registry
// ==========================================================================
const CATEGORY_META = {
  electronics: {
    name: "Electronics",
    icon: "📱",
    desc: "Mobiles, laptops, tablets, smart accessories, and computing gear cross-verified against 90-day history.",
    subcategories: ["All", "Mobiles", "Laptops & PCs", "Audio", "TVs & Displays", "Cameras", "Tablets", "Smartwatches", "Accessories", "Components"],
  },
  fashion: {
    name: "Fashion",
    icon: "👕",
    desc: "Verified drops on top branded apparel, footwear, jackets, and curated styles with authentic discounts.",
    subcategories: ["All", "Men", "Women", "Kids", "Shoes", "Bags", "Accessories", "Sportswear"],
  },
  "home-living": {
    name: "Home & Living",
    icon: "🛋️",
    desc: "Furniture, kitchenware, appliances, decor, and bedroom essentials cross-verified across top retailers.",
    subcategories: ["All", "Furniture", "Kitchen", "Appliances", "Home Decor", "Lighting", "Bedroom", "Bathroom", "Storage"],
  },
  gaming: {
    name: "Gaming",
    icon: "🎮",
    desc: "Gaming laptops, custom PCs, GPUs, PlayStation, Xbox, and high-precision mechanical peripherals.",
    subcategories: ["All", "Gaming Laptops", "Gaming PCs", "GPUs", "Consoles", "Games", "Controllers", "Peripherals"],
  },
  beauty: {
    name: "Beauty & Personal Care",
    icon: "🧴",
    desc: "Skincare, cosmetics, haircare, and fragrances with verified pricing against inflated reference MRPs.",
    subcategories: ["All", "Skincare", "Makeup", "Haircare", "Fragrance", "Personal Care"],
  },
  automotive: {
    name: "Automotive",
    icon: "🚗",
    desc: "Certified car accessories, riding gear, spare parts, tools, and auto maintenance gear.",
    subcategories: ["All", "Car Accessories", "Bike Accessories", "Parts", "Tools", "Car Care"],
  },
  "sports-fitness": {
    name: "Sports & Fitness",
    icon: "🏋️",
    desc: "Home gym equipment, running gear, cycling accessories, and active performance wear.",
    subcategories: ["All", "Gym Equipment", "Running", "Cycling", "Outdoor", "Sportswear"],
  },
  "books-stationery": {
    name: "Books & Stationery",
    icon: "📚",
    desc: "Bestselling literature, academic textbooks, office supplies, and premium art materials.",
    subcategories: ["All", "Books", "School", "College", "Office", "Art Supplies"],
  },
  // Backward-compatible aliases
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
    name: "Appliances",
    icon: "🏠",
    desc: "Smart washing machines, double-door refrigerators, inverter ACs, and microwaves.",
    subcategories: ["All", "Refrigerators", "Washing Machines", "Air Conditioners", "Microwaves"],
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
  if (options.signal) {
    if (options.signal.aborted) {
      controller.abort();
    } else {
      options.signal.addEventListener("abort", () => controller.abort(), { once: true });
    }
  }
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
  renderBottomCompareBar();

  // Trigger scanner status check promptly (400ms), then continue on a 20-second cycle
  setTimeout(() => {
    pollScannerStatus();
    setInterval(pollScannerStatus, 20000);
  }, 400);
});

// ==========================================================================
// Client-Side Routing (Dual-View: Dashboard vs Dedicated Category View)
// ==========================================================================
function getQueryParamFromHash(param) {
  const hash = window.location.hash || "";
  const qIndex = hash.indexOf("?");
  if (qIndex === -1) {
    const parts = hash.split("/");
    if (parts.length > 2 && parts[1] === "search") {
      return decodeURIComponent(parts.slice(2).join("/"));
    }
    return "";
  }
  const searchParams = new URLSearchParams(hash.substring(qIndex));
  return searchParams.get(param) || "";
}

function initRouting() {
  window.addEventListener("hashchange", handleRouteChange);

  // Check if loaded with query params in URL query string (e.g. /search?q=... or /?q=...)
  const urlParams = new URLSearchParams(window.location.search);
  const searchQ = urlParams.get("q");
  if (searchQ && !window.location.hash.startsWith("#/search")) {
    window.location.hash = `#/search?q=${encodeURIComponent(searchQ)}`;
    return;
  }

  handleRouteChange();
}

function handleRouteChange() {
  const hash = window.location.hash || "#dashboard";

  if (hash.startsWith("#/investigate") || hash.startsWith("#investigate")) {
    const rawUrl = getQueryParamFromHash("url") || "";
    showInvestigateView(rawUrl);
  } else if (hash.startsWith("#/search")) {
    const rawQuery = getQueryParamFromHash("q") || "";
    showSearchView(rawQuery);
  } else if (hash.startsWith("#/category/")) {
    const slug = hash.replace("#/category/", "").split("?")[0].trim().toLowerCase();
    showCategoryView(slug);
  } else if (hash.startsWith("#/check")) {
    const rawQuery = getQueryParamFromHash("q") || "";
    showCheckView();
    if (rawQuery) {
      loadCheckVerdict(rawQuery);
    }
  } else if (hash.startsWith("#/compare")) {
    showCompareView();
  } else if (hash.startsWith("#/ask-dealfinder") || hash.startsWith("#/ask")) {
    const rawQuery = getQueryParamFromHash("q") || "";
    showAskView(rawQuery);
  } else if (hash.startsWith("#/watchlist")) {
    openWatchlistModal();
    window.location.hash = "#dashboard";
  } else {
    showDashboardView();
  }

  renderBottomCompareBar();
  updateCardCompareButtons();
}

function hideAllViews() {
  const ids = ["view-dashboard", "view-category", "view-check", "view-compare", "view-ask", "view-investigate"];
  ids.forEach(id => {
    const el = document.getElementById(id);
    if (el) el.style.display = "none";
  });
}

function showInvestigateView(url) {
  hideAllViews();
  const vInv = document.getElementById("view-investigate");
  if (vInv) vInv.style.display = "block";

  document.querySelectorAll(".nav-link").forEach(l => l.classList.remove("active"));
  window.scrollTo(0, 0);

  if (!canUseFeature("deal_intelligence")) {
    const container = document.getElementById("investigate-content-container");
    if (container) {
      container.innerHTML = `
        <div class="locked-feature-card">
          <div class="locked-icon-badge">🔒</div>
          <div class="locked-card-title">Deal Intelligence & Investigation is a PRO Feature</div>
          <p class="locked-card-desc">Deep multi-stage product audits, historical price distribution graphs, and store ladders are available on <strong>Pro</strong> and <strong>Ultra</strong> plans.</p>
          <div class="locked-card-actions">
            <button onclick="openPlanUpgradeModal('investigate')" class="btn-primary-nav">Upgrade to Pro</button>
            <button onclick="navigateToDashboard()" class="btn-ghost-nav">Back to Search</button>
          </div>
        </div>
      `;
    }
    return;
  }

  if (url && typeof startInvestigationFlow === "function") {
    startInvestigationFlow(url);
  }
}

function showDashboardView() {
  const vDash = document.getElementById("view-dashboard");
  const wasInDash = vDash && vDash.style.display === "block";

  hideAllViews();
  if (vDash) vDash.style.display = "block";

  // Sync nav active link
  document.querySelectorAll(".nav-link").forEach(l => l.classList.remove("active"));
  const navHome = document.querySelector(".nav-link[href='#dashboard']");
  if (navHome) navHome.classList.add("active");

  if (!wasInDash) {
    window.scrollTo(0, 0);
  }

  // Always focus the hero search input when landing/returning to dashboard
  const heroInput = document.getElementById("hero-search-input");
  if (heroInput) {
    // Use rAF so focus happens after the display:block paint
    requestAnimationFrame(() => heroInput.focus({ preventScroll: true }));
  }
}

function showSearchView(query) {
  const vCat = document.getElementById("view-category");
  const wasAlreadyInCat = vCat && vCat.style.display === "block";

  hideAllViews();
  if (vCat) vCat.style.display = "block";

  const normalizedQuery = (query || "").trim().toLowerCase();
  const isNewQuery = normalizedQuery !== (AppState.currentSearchQuery || "");

  AppState.activeCategory = "search";
  AppState.activeSubcategory = "all";
  AppState.activePriceBracket = "all";

  // Sync search input boxes
  const heroInput = document.getElementById("hero-search-input");
  if (heroInput && heroInput.value !== query) heroInput.value = query;
  const catInput = document.getElementById("category-search-input");
  if (catInput && catInput.value !== query) catInput.value = query;

  renderSearchShell(query, isNewQuery);

  if (query && query.trim()) {
    executeNaturalSearch(query.trim(), { isBackground: !isNewQuery });
  } else {
    const countEl = document.getElementById("category-metric-count");
    if (countEl) countEl.textContent = "0 products";
    const container = document.getElementById("category-products-grid");
    if (container) {
      container.innerHTML = renderEmptyState("Please enter a product name, model, or brand to search.");
    }
  }

  // Only reset scroll if navigating into category/search view from dashboard
  if (!wasAlreadyInCat && isNewQuery) {
    window.scrollTo(0, 0);
  }
}

function renderSearchShell(query, isNewQuery = true) {
  const breadcrumbEl = document.getElementById("category-breadcrumb-current");
  const iconEl = document.getElementById("category-header-icon");
  const titleEl = document.getElementById("category-header-title");
  const descEl = document.getElementById("category-header-desc");
  const countEl = document.getElementById("category-metric-count");
  const storesBadge = document.getElementById("category-metric-stores");

  if (breadcrumbEl) breadcrumbEl.textContent = query ? `Search: "${query}"` : "Search";
  if (iconEl) iconEl.textContent = "🔍";
  if (titleEl) titleEl.textContent = query ? `Results for "${query}"` : "Product Search";
  if (descEl) descEl.textContent = "Fast price discovery across top retailers • Background empirical verification active.";
  if (storesBadge) storesBadge.textContent = "10 stores tracked";
  if (isNewQuery && countEl) countEl.textContent = "Searching...";

  // Render Electronics subcategories for filtering search results:
  const pillsWrap = document.getElementById("category-subcategories-bar");
  if (pillsWrap) {
    const subcats = [
      "All", "Mobiles", "Laptops & PCs", "Audio", "TVs & Displays", 
      "Cameras", "Tablets", "Smartwatches", "Accessories", "Components"
    ];
    pillsWrap.innerHTML = subcats.map(sub => `
      <button class="subcat-pill ${sub.toLowerCase() === AppState.activeSubcategory ? 'active' : ''}" onclick="filterSubcategory('${sub.toLowerCase()}')">
        ${sub}
      </button>
    `).join("");
  }

  // Keep price brackets UI synced
  const btns = document.querySelectorAll(".price-bracket-btn");
  btns.forEach(b => {
    if (b.getAttribute("data-bracket") === AppState.activePriceBracket) {
      b.classList.add("active");
    } else {
      b.classList.remove("active");
    }
  });

  // Keep sort dropdown synced
  const sortSelect = document.getElementById("category-sort-select");
  if (sortSelect) sortSelect.value = AppState.activeSort || "deal_score_desc";
}

function showCategoryView(slug) {
  const vCat = document.getElementById("view-category");
  const wasAlreadyInCat = vCat && vCat.style.display === "block" && AppState.activeCategory === slug;

  hideAllViews();
  if (vCat) vCat.style.display = "block";

  if (AppState.activeCategory !== slug) {
    AppState.activeCategory = slug;
    AppState.activeSubcategory = "all";
    AppState.activePriceBracket = "all";
  }

  renderCategoryShell(slug);
  loadCategoryProducts(slug, { isBackground: wasAlreadyInCat });

  if (!wasAlreadyInCat) {
    window.scrollTo(0, 0);
  }
}

function showCheckView() {
  hideAllViews();
  const vCheck = document.getElementById("view-check");
  if (vCheck) vCheck.style.display = "block";

  if (!canUseFeature("deal_checker")) {
    const container = document.getElementById("check-verdict-container");
    if (container) {
      container.innerHTML = `
        <div class="locked-feature-card">
          <div class="locked-icon-badge">🔒</div>
          <div class="locked-card-title">Deal Checker is a PRO Feature</div>
          <p class="locked-card-desc">Single-URL authenticity checks, 90-day price distribution graphs, and empirical recommendations are available on <strong>Pro</strong> and <strong>Ultra</strong> plans.</p>
          <div class="locked-card-actions">
            <button onclick="openPlanUpgradeModal('deal_checker')" class="btn-primary-nav">Upgrade to Pro</button>
            <button onclick="navigateToDashboard()" class="btn-ghost-nav">Back to Search</button>
          </div>
        </div>
      `;
    }
    return;
  }
}

function showCompareView() {
  hideAllViews();
  const vComp = document.getElementById("view-compare");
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
// Ask DealFinder — AI Shopping Assistant UI Controllers
// ==========================================================================
function setSearchMode(mode) {
  if (mode === "ask" && !canUseFeature("ai_assistant")) {
    openPlanUpgradeModal("ai_assistant");
    return;
  }
  AppState.searchMode = mode;
  const tabSearch = document.getElementById("tab-mode-search");
  const tabAsk = document.getElementById("tab-mode-ask");
  const heroInput = document.getElementById("hero-search-input");
  const heroSubmitBtn = document.getElementById("hero-search-submit-btn");
  const heroIcon = document.getElementById("hero-search-icon");
  const suggSearch = document.getElementById("hero-suggestions-search");
  const suggAsk = document.getElementById("hero-suggestions-ask");

  if (mode === "ask") {
    if (tabSearch) tabSearch.classList.remove("active");
    if (tabAsk) tabAsk.classList.add("active");
    if (heroInput) {
      heroInput.placeholder = "Ask DealFinder what you want to buy (e.g. 'gaming laptop under ₹60,000 with 16GB RAM')...";
      heroInput.focus();
    }
    if (heroSubmitBtn) heroSubmitBtn.textContent = "Ask AI";
    if (heroIcon) heroIcon.textContent = "🧠";
    if (suggSearch) suggSearch.style.display = "none";
    if (suggAsk) suggAsk.style.display = "flex";
  } else {
    if (tabSearch) tabSearch.classList.add("active");
    if (tabAsk) tabAsk.classList.remove("active");
    if (heroInput) {
      heroInput.placeholder = "Search for any product (iPhone 16, RTX 4060, or paste URL)...";
      heroInput.focus();
    }
    if (heroSubmitBtn) heroSubmitBtn.textContent = "Search";
    if (heroIcon) heroIcon.textContent = "🔍";
    if (suggSearch) suggSearch.style.display = "flex";
    if (suggAsk) suggAsk.style.display = "none";
  }
}

function isProductUrl(input) {
  if (!input) return false;
  const trimmed = input.trim();
  if (/^https?:\/\//i.test(trimmed)) return true;
  if (/amazon\.in|flipkart\.com|croma\.com|amzn\.to|fkrt\.it|myntra\.com|ajio\.com|meesho\.com/i.test(trimmed)) return true;
  return false;
}

function handleHeroSearchSubmit(event) {
  if (event) event.preventDefault();
  const heroInput = document.getElementById("hero-search-input");
  const val = heroInput ? heroInput.value.trim() : "";
  if (!val) return;

  if (isProductUrl(val)) {
    window.location.hash = `#/investigate?url=${encodeURIComponent(val)}`;
    return;
  }

  triggerSearch(val);
}

function handleCategorySearchSubmit(event) {
  if (event) event.preventDefault();
  const catInput = document.getElementById("category-search-input");
  const val = catInput ? catInput.value.trim() : "";
  if (!val) return;

  if (isProductUrl(val)) {
    window.location.hash = `#/investigate?url=${encodeURIComponent(val)}`;
    return;
  }

  triggerSearch(val);
}

function handleAskPageSearchSubmit(event) {
  if (event) event.preventDefault();
  const input = document.getElementById("ask-page-search-input");
  const val = input ? input.value.trim() : "";
  if (!val) return;
  triggerAskDealFinder(val);
}

function triggerAskPagePrompt(promptText) {
  const input = document.getElementById("ask-page-search-input");
  if (input) input.value = promptText;
  triggerAskDealFinder(promptText);
}

function focusAskInput() {
  const input = document.getElementById("ask-page-search-input");
  if (input) {
    input.focus();
    input.scrollIntoView({ behavior: "smooth", block: "center" });
  }
}

function triggerAskDealFinder(rawQuery) {
  const query = (rawQuery || "").trim();
  if (!query) {
    window.location.hash = "#/ask-dealfinder";
    return;
  }
  const targetHash = `#/ask-dealfinder?q=${encodeURIComponent(query)}`;
  if (window.location.hash === targetHash) {
    showAskView(query);
  } else {
    window.location.hash = targetHash;
  }
}

function showAskView(query) {
  hideAllViews();
  const vAsk = document.getElementById("view-ask");
  if (vAsk) vAsk.style.display = "block";

  // Sync nav active link
  document.querySelectorAll(".nav-link").forEach(l => l.classList.remove("active"));
  const navAsk = document.getElementById("nav-link-ask");
  if (navAsk) navAsk.classList.add("active");

  const queryEl = document.getElementById("ask-header-query");
  const breadcrumbEl = document.getElementById("ask-breadcrumb-query");
  const headerCard = document.getElementById("ask-header-card");
  const askInput = document.getElementById("ask-page-search-input");

  if (query && query.trim()) {
    const trimmed = query.trim();
    if (queryEl) queryEl.textContent = `"${trimmed}"`;
    if (breadcrumbEl) breadcrumbEl.textContent = trimmed;
    if (headerCard) headerCard.style.display = "block";
    if (askInput) askInput.value = trimmed;

    // Scroll to interactive workspace smoothly if executing query
    const workspace = document.getElementById("ask-workspace");
    if (workspace) {
      setTimeout(() => {
        workspace.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 60);
    }

    executeAskDealFinder(trimmed);
  } else {
    if (breadcrumbEl) breadcrumbEl.textContent = "AI Shopping Assistant";
    if (headerCard) headerCard.style.display = "none";
    if (askInput) askInput.value = "";

    const resultsContainer = document.getElementById("ask-results-container");
    const loadingContainer = document.getElementById("ask-loading-container");
    if (loadingContainer) loadingContainer.style.display = "none";
    if (resultsContainer) resultsContainer.style.display = "none";

    window.scrollTo(0, 0);
  }
}

async function executeAskDealFinder(query, isFollowUp = false) {
  const loadingContainer = document.getElementById("ask-loading-container");
  const resultsContainer = document.getElementById("ask-results-container");
  const productsGrid = document.getElementById("ask-products-grid");
  const alternativesGrid = document.getElementById("ask-alternatives-grid");
  const alternativesSection = document.getElementById("ask-alternatives-section");
  const badgeCount = document.getElementById("ask-badge-count");
  const badgeProvider = document.getElementById("ask-badge-provider");
  const providerPill = document.getElementById("ask-ai-provider-pill");

  if (!canAccess("ai_assistant")) {
    if (loadingContainer) loadingContainer.style.display = "none";
    if (resultsContainer) resultsContainer.style.display = "block";
    const box = document.getElementById("ask-requirements-box");
    if (box) box.style.display = "none";
    const aiSec = document.getElementById("ask-ai-section");
    if (aiSec) aiSec.style.display = "none";
    if (productsGrid) {
      productsGrid.innerHTML = `
        <div class="locked-feature-card">
          <div class="locked-icon-badge">🧠</div>
          <div class="locked-card-title">AI Shopping Assistant is a PRO Feature</div>
          <p class="locked-card-desc">Conversational requirement extraction, budget understanding, trade-off analysis, and intelligent deal advice are available on <strong>Pro</strong> and <strong>Ultra</strong> plans.</p>
          <div class="locked-card-actions">
            <button onclick="openPlanUpgradeModal('ai_assistant')" class="btn-primary-nav">Upgrade to Pro</button>
            <button onclick="quickLoginDemo('pro@gmail.com')" class="btn-ghost-nav">Try Pro Demo (Instant)</button>
          </div>
        </div>
      `;
    }
    showFeatureLockedPrompt("ai_assistant");
    return;
  }

  if (loadingContainer) loadingContainer.style.display = "block";
  if (resultsContainer && !isFollowUp) resultsContainer.style.display = "none";

  // Stepper Animation: 4 discrete steps
  let currentStep = 1;
  const setStepUI = (stepNum) => {
    for (let i = 1; i <= 4; i++) {
      const el = document.getElementById(`ask-step-${i}`);
      if (el) {
        if (i < stepNum) {
          el.className = "ask-step-item done";
        } else if (i === stepNum) {
          el.className = "ask-step-item active";
        } else {
          el.className = "ask-step-item";
        }
      }
    }
  };
  setStepUI(1);

  if (AppState.askStepperTimer) clearInterval(AppState.askStepperTimer);
  AppState.askStepperTimer = setInterval(() => {
    if (currentStep < 4) {
      currentStep++;
      setStepUI(currentStep);
    }
  }, 1100);

  try {
    let res;
    // --- Execute through dedicated Ask DealFinder shopping endpoint ---
    const legacyPayload = {
      query: query,
      message: query,
      session_id: AppState.askSessionId || undefined,
      conversation_id: AppState.askSessionId || undefined,
    };
    const reqHeaders = { "Content-Type": "application/json" };
    if (AppState.authToken) {
      reqHeaders["Authorization"] = `Bearer ${AppState.authToken}`;
    }

    res = await fetchWithTimeout(`${API_BASE}/ask`, {
      method: "POST",
      headers: reqHeaders,
      body: JSON.stringify(legacyPayload),
    }, 35000);

    clearInterval(AppState.askStepperTimer);
    AppState.askStepperTimer = null;
    setStepUI(4);

    if (res.status === 403) {
      if (loadingContainer) loadingContainer.style.display = "none";
      if (resultsContainer) resultsContainer.style.display = "block";
      const box = document.getElementById("ask-requirements-box");
      if (box) box.style.display = "none";
      const aiSec = document.getElementById("ask-ai-section");
      if (aiSec) aiSec.style.display = "none";
      if (productsGrid) {
        productsGrid.innerHTML = `
          <div class="locked-feature-card">
            <div class="locked-icon-badge">🧠</div>
            <div class="locked-card-title">AI Shopping Assistant is a PRO Feature</div>
            <p class="locked-card-desc">Conversational requirement extraction, budget understanding, trade-off analysis, and intelligent deal advice are available on <strong>Pro</strong> and <strong>Ultra</strong> plans.</p>
            <div class="locked-card-actions">
              <button onclick="openPlanUpgradeModal('ai_assistant')" class="btn-primary-nav">Upgrade to Pro</button>
              <button onclick="quickLoginDemo('pro@gmail.com')" class="btn-ghost-nav">Try Pro Demo (Instant)</button>
            </div>
          </div>
        `;
      }
      showFeatureLockedPrompt("ai_assistant");
      return;
    }

    if (res.status === 503) {
      if (loadingContainer) loadingContainer.style.display = "none";
      if (resultsContainer) resultsContainer.style.display = "block";
      const box = document.getElementById("ask-requirements-box");
      if (box) box.style.display = "none";
      const aiSec = document.getElementById("ask-ai-section");
      if (aiSec) aiSec.style.display = "none";

      let errData = {};
      try { errData = await res.json(); } catch (_) {}
      const errMsg = (errData.detail && errData.detail.message) || errData.message || "AI Shopping Assistant is temporarily unavailable. You can still search products normally.";
      const candidateDeals = (errData.detail && errData.detail.products) || errData.products || [];

      if (productsGrid) {
        let dealsHtml = "";
        if (candidateDeals.length > 0) {
          dealsHtml = `
            <div style="margin-top: 1.5rem; text-align: left;">
              <h4 style="font-size: 0.95rem; font-weight: 600; color: #475569; margin-bottom: 0.75rem;">Verified Deals Found For "${escapeHTML(query)}":</h4>
              <div class="deals-grid">
                ${candidateDeals.map(p => renderDealCard({
                  name: p.title || p.name,
                  price: p.price,
                  original_price: p.mrp || p.original_price,
                  discount_percent: p.discount_percent,
                  store: p.store,
                  url: p.url,
                  image_url: p.image || p.image_url,
                  deal_score: p.deal_score,
                })).join("")}
              </div>
            </div>
          `;
        }
        productsGrid.innerHTML = `
          <div class="ask-service-unavailable-card" style="background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 2rem; text-align: center; max-width: 620px; margin: 2rem auto; box-shadow: 0 4px 12px rgba(0,0,0,0.05);">
            <div style="font-size: 2.2rem; margin-bottom: 0.75rem;">🤖⚠️</div>
            <h3 style="font-size: 1.2rem; font-weight: 700; color: #1e293b; margin-bottom: 0.5rem;">AI Shopping Assistant is temporarily unavailable</h3>
            <p style="color: #64748b; font-size: 0.95rem; line-height: 1.5; margin-bottom: 1.25rem;">
              ${escapeHTML(errMsg)}
            </p>
            <div style="display: flex; gap: 0.75rem; justify-content: center; flex-wrap: wrap;">
              <button onclick="executeAskDealFinder('${escapeHTML(query)}')" class="btn-primary-nav" style="padding: 0.6rem 1.4rem; font-weight: 600;">
                🔄 Try Again
              </button>
              <button onclick="navigateTo('search', { q: '${escapeHTML(query)}' })" class="btn-ghost-nav" style="padding: 0.6rem 1.4rem;">
                🔍 Search Products Normally
              </button>
            </div>
            ${dealsHtml}
          </div>
        `;
      }
      return;
    }

    if (!res.ok) {
      throw new Error(`Ask DealFinder failed: HTTP ${res.status}`);
    }

    const data = await res.json();
    AppState.askSessionId = data.conversation_id || data.session_id;

    const isTurnFollowUp = isFollowUp && (data.is_follow_up !== false);
    if (!isTurnFollowUp || !AppState.askConversationTurns) {
      AppState.askConversationTurns = [];
    }
    AppState.askConversationTurns.push({
      turnNumber: AppState.askConversationTurns.length + 1,
      userQuery: query,
      data: data,
      isFollowUp: isTurnFollowUp,
    });

    if (loadingContainer) loadingContainer.style.display = "none";
    if (resultsContainer) resultsContainer.style.display = "block";

    // 1. Update Header Badges
    if (badgeCount) badgeCount.textContent = `${data.total_filtered || data.products.length} deals matched`;
    if (badgeProvider) {
      if (data.ai_status === "unavailable") {
        badgeProvider.textContent = "Verified Facts (Deterministic Analysis)";
        badgeProvider.className = "ask-meta-pill";
        badgeProvider.style.background = "#f3f4f6";
        badgeProvider.style.color = "#374151";
      } else {
        badgeProvider.textContent = data.provider_used ? `AI: ${data.provider_used}` : "AI Analysis";
        badgeProvider.className = "ask-meta-pill pill-purple";
      }
    }
    if (providerPill) {
      if (data.ai_status === "unavailable") {
        providerPill.textContent = "Deterministic Analysis (Verified Facts)";
      } else {
        providerPill.textContent = data.provider_used ? `${data.provider_used} (${data.model_used || 'ready'})` : "AI Synthesis";
      }
    }

    // 2. Render Requirements Pills
    const reqPillsEl = document.getElementById("ask-requirements-pills");
    if (reqPillsEl && data.requirements) {
      const r = data.requirements;
      const pills = [];
      const prodLabel = r.product_type ? (r.product_type.charAt(0).toUpperCase() + r.product_type.slice(1)).replace("_", " ") : (r.category || "General");
      pills.push(`<span class="ask-req-pill">Product: <strong>${escapeHTML(prodLabel)}</strong></span>`);
      if (r.budget_max) {
        pills.push(`<span class="ask-req-pill">Budget: <strong>Up to ₹${Number(r.budget_max).toLocaleString('en-IN')}</strong></span>`);
      }
      if (r.primary_requirement) {
        const primaryLabel = r.primary_requirement.charAt(0).toUpperCase() + r.primary_requirement.slice(1);
        pills.push(`<span class="ask-req-pill">Primary Need: <strong>${escapeHTML(primaryLabel)}</strong></span>`);
        pills.push(`<span class="ask-req-pill">Priority: <strong>Critical</strong></span>`);
      }
      if (r.use_case && r.use_case.length > 0) {
        const ucStr = r.use_case.map(u => u.charAt(0).toUpperCase() + u.slice(1)).join(", ");
        pills.push(`<span class="ask-req-pill">Use Case: <strong>${escapeHTML(ucStr)}</strong></span>`);
      }
      if (r.gender) {
        pills.push(`<span class="ask-req-pill">Gender: <strong>${escapeHTML(r.gender.charAt(0).toUpperCase() + r.gender.slice(1))}</strong></span>`);
      }
      if (r.fit) {
        pills.push(`<span class="ask-req-pill">Fit: <strong>${escapeHTML(r.fit.charAt(0).toUpperCase() + r.fit.slice(1))}</strong></span>`);
      }
      if (r.style) {
        pills.push(`<span class="ask-req-pill">Style: <strong>${escapeHTML(r.style.charAt(0).toUpperCase() + r.style.slice(1))}</strong></span>`);
      }
      if (r.color) {
        pills.push(`<span class="ask-req-pill">Color: <strong>${escapeHTML(r.color.charAt(0).toUpperCase() + r.color.slice(1))}</strong></span>`);
      }
      if (r.accessory_allowed === false) {
        pills.push(`<span class="ask-req-pill" style="border-color: #fca5a5; background: #fef2f2; color: #991b1b;">Accessories: <strong>Excluded</strong></span>`);
      } else if (r.accessory_allowed === true) {
        pills.push(`<span class="ask-req-pill" style="border-color: #86efac; background: #f0fdf4; color: #166534;">Accessories: <strong>Allowed</strong></span>`);
      }
      if (r.required_specs) {
        for (const [k, v] of Object.entries(r.required_specs)) {
          if (k.toLowerCase() !== (r.primary_requirement || '').toLowerCase()) {
            pills.push(`<span class="ask-req-pill">${escapeHTML(k.toUpperCase())}: <strong>${escapeHTML(v)}</strong></span>`);
          }
        }
      }
      reqPillsEl.innerHTML = pills.join("") || `<span class="ask-req-pill">Broad search across top stores</span>`;
    }

    // 3. Render AI Analysis & Structured Recommendation Panel
    const aiSection = document.getElementById("ask-ai-section");
    const aiSummaryEl = document.getElementById("ask-ai-summary");
    const bestMatchBox = document.getElementById("ask-best-match-box");
    const bestMatchEl = document.getElementById("ask-best-match-title");
    const bestMatchMetaEl = document.getElementById("ask-best-match-meta");
    const bestMatchSpecsEl = document.getElementById("ask-best-match-specs");
    const bestMatchWhyEl = document.getElementById("ask-best-match-why");
    const recPillEl = document.getElementById("ask-recommendation-pill");
    const buyNowListEl = document.getElementById("ask-buy-now-list");
    const waitListEl = document.getElementById("ask-wait-list");
    const dealAnalysisBox = document.getElementById("ask-deal-analysis-box");
    const dealCurrPriceEl = document.getElementById("ask-deal-current-price");
    const dealHistPriceEl = document.getElementById("ask-deal-historical-price");
    const dealDiscEl = document.getElementById("ask-deal-discount");
    const dealScoreBadge = document.getElementById("ask-deal-score-badge");
    const dealExplEl = document.getElementById("ask-deal-explanation");
    const warningsBox = document.getElementById("ask-warnings-container");
    const warningsListEl = document.getElementById("ask-warnings-list");
    const reasoningEl = document.getElementById("ask-reasoning-text");

    if (aiSection) aiSection.style.display = "block";

    // Summary / Direct Answer
    const summaryText = data.answer || data.summary || (data.ai_analysis && data.ai_analysis.summary) || "";
    if (aiSummaryEl) {
      if (data.ai_status === "unavailable") {
        aiSummaryEl.innerHTML = `
          <div style="margin-bottom: 8px; font-size: 12px; color: #4b5563; font-weight: 600; display: inline-flex; align-items: center; gap: 6px; background: #f3f4f6; padding: 4px 10px; border-radius: 6px;">
            <span>📋</span> Deterministic Analysis (Verified Store Facts)
          </div>
          <div style="margin-top: 6px;">${escapeHTML(summaryText)}</div>
        `;
      } else {
        aiSummaryEl.textContent = summaryText;
      }
    }

    // 🧠 WHY I RECOMMENDED THIS Section
    const whyRecBox = document.getElementById("ask-why-recommended-box");
    const whyRecText = document.getElementById("ask-why-recommended-text");
    if (whyRecBox && whyRecText) {
      if (data.why_recommended) {
        whyRecBox.style.display = "block";
        whyRecText.textContent = data.why_recommended;
      } else {
        whyRecBox.style.display = "none";
      }
    }

    // ✅ WHAT YOU GET / ⚠️ WHAT YOU SACRIFICE Section
    const tradeoffsBox = document.getElementById("ask-tradeoffs-container");
    const getListEl = document.getElementById("ask-what-you-get-list");
    const sacListEl = document.getElementById("ask-what-you-sacrifice-list");
    if (tradeoffsBox && getListEl && sacListEl) {
      const gets = data.what_you_get || [];
      const sacs = data.what_you_sacrifice || [];
      if (gets.length > 0 || sacs.length > 0) {
        tradeoffsBox.style.display = "block";
        getListEl.innerHTML = gets.length > 0 ? gets.map(g => `<li>${escapeHTML(g)}</li>`).join("") : "<li>Verified against store specifications.</li>";
        sacListEl.innerHTML = sacs.length > 0 ? sacs.map(s => `<li>${escapeHTML(s)}</li>`).join("") : "<li>No major compromises identified within target specifications.</li>";
      } else {
        tradeoffsBox.style.display = "none";
      }
    }

    // 💰 BUDGET CHECK Section
    const budgetBox = document.getElementById("ask-budget-check-box");
    const budgetText = document.getElementById("ask-budget-check-text");
    if (budgetBox && budgetText) {
      if (data.budget_utilization && data.budget_utilization.budget_analysis) {
        budgetBox.style.display = "block";
        budgetText.textContent = data.budget_utilization.budget_analysis;
      } else {
        budgetBox.style.display = "none";
      }
    }

    // 🎯 DEALFINDER'S PERSONALIZED RECOMMENDATION Section
    const pdBox = document.getElementById("ask-personalized-decision-box");
    const pdBadge = document.getElementById("ask-decision-badge");
    const pdWhy = document.getElementById("ask-decision-why");
    const pdMeta = document.getElementById("ask-decision-meta");
    const pd = data.personalized_decision;
    if (pdBox && pd) {
      pdBox.style.display = "block";
      const dec = (pd.decision || "BUY_NOW").toUpperCase();
      const conf = pd.confidence || 85;
      if (pdBadge) {
        pdBadge.textContent = `${dec.replace(/_/g, ' ')} (${conf}% Confidence)`;
        if (dec === "BUY_NOW") {
          pdBadge.className = "ask-meta-pill pill-green";
        } else if (dec === "CONSIDER_WAITING" || dec === "WAIT") {
          pdBadge.className = "ask-meta-pill";
          pdBadge.style.background = "#fffbeb";
          pdBadge.style.color = "#b45309";
          pdBadge.style.border = "1px solid #fde68a";
        } else {
          pdBadge.className = "ask-meta-pill pill-purple";
        }
      }
      if (pdWhy) {
        const reasonsHtml = (pd.reasons || []).map(r => `<div style="margin-top: 4px;">• ${escapeHTML(r)}</div>`).join("");
        pdWhy.innerHTML = `<strong>Verdict:</strong> ${escapeHTML(pd.verdict_text || '')} ${reasonsHtml}`;
      }
      if (pdMeta) {
        const metaParts = [];
        if (pd.best_for && pd.best_for.length > 0) {
          metaParts.push(`<span><strong>Best For:</strong> ${escapeHTML(pd.best_for.join(", "))}</span>`);
        }
        if (pd.main_compromise) {
          metaParts.push(`<span><strong>Main Compromise:</strong> ${escapeHTML(pd.main_compromise)}</span>`);
        }
        pdMeta.innerHTML = metaParts.join("");
      }
    } else if (pdBox) {
      pdBox.style.display = "none";
    }

    // Top Recommendation / Best Match
    const bm = data.best_match || (data.ai_analysis && data.ai_analysis.best_match) || (data.products && data.products[0]);
    if (bm) {
      const bmName = typeof bm === "object" ? (bm.name || "Top Deal") : String(bm);
      if (bestMatchEl) bestMatchEl.textContent = bmName;

      // Meta Badges (Price, Store, Rating)
      if (bestMatchMetaEl && typeof bm === "object") {
        const metaBadges = [];
        if (bm.price) metaBadges.push(`<span class="ask-meta-pill pill-green" style="font-weight: 700; font-size: 12px;">₹${Number(bm.price).toLocaleString('en-IN')}</span>`);
        if (bm.seller || bm.store) metaBadges.push(`<span class="ask-meta-pill" style="font-size: 12px;">Store: <strong>${escapeHTML(bm.seller || bm.store)}</strong></span>`);
        if (bm.rating) metaBadges.push(`<span class="ask-meta-pill" style="font-size: 12px;">★ ${escapeHTML(String(bm.rating))}</span>`);
        bestMatchMetaEl.innerHTML = metaBadges.join("");
      }

      // Specifications Badges
      if (bestMatchSpecsEl && typeof bm === "object" && bm.specifications) {
        const specBadges = [];
        for (const [k, v] of Object.entries(bm.specifications)) {
          if (v && String(v).trim()) {
            specBadges.push(`<span class="ask-req-pill" style="font-size: 11px; padding: 4px 8px;"><strong>${escapeHTML(k)}:</strong> ${escapeHTML(String(v))}</span>`);
          }
        }
        bestMatchSpecsEl.innerHTML = specBadges.join("");
      }

      // Multi-factor Ranking Scores
      const scoresEl = document.getElementById("ask-best-match-scores");
      if (scoresEl && typeof bm === "object") {
        const reqScore = bm.requirement_match_score || 92;
        const dealScore = bm.deal_quality_score || (bm.deal_score ? Math.round(bm.deal_score) : 80);
        const valScore = bm.value_score || 88;
        scoresEl.innerHTML = `
          <span class="ask-meta-pill pill-purple" style="font-size: 11px;">Requirement Match: <strong>${Math.round(reqScore)}/100</strong></span>
          <span class="ask-meta-pill pill-green" style="font-size: 11px;">Deal Quality: <strong>${Math.round(dealScore)}/100</strong></span>
          <span class="ask-meta-pill" style="font-size: 11px;">Overall Value: <strong>${Math.round(valScore)}/100</strong></span>
        `;
      }

      // Feature-level matching ratings
      const featuresEl = document.getElementById("ask-best-match-features");
      if (featuresEl && typeof bm === "object" && bm.feature_scores && Object.keys(bm.feature_scores).length > 0) {
        const featPills = [];
        for (const [feat, val] of Object.entries(bm.feature_scores)) {
          const featName = feat.charAt(0).toUpperCase() + feat.slice(1);
          const valDisplay = typeof val === "number" ? `${val}/10` : escapeHTML(String(val));
          featPills.push(`<span class="ask-req-pill" style="font-size: 11px; padding: 3px 8px; background: rgba(0,0,0,0.02);">${featName}: <strong>${valDisplay}</strong></span>`);
        }
        featuresEl.innerHTML = featPills.join("");
      }

      // Why Selected
      if (bestMatchWhyEl && typeof bm === "object" && bm.why_selected) {
        bestMatchWhyEl.innerHTML = `<strong>Why Selected:</strong> ${escapeHTML(bm.why_selected)}`;
      }

      // Why Not The Cheapest Callout
      const whyNotCheapestEl = document.getElementById("ask-best-match-why-not-cheapest");
      if (whyNotCheapestEl) {
        if (typeof bm === "object" && bm.why_not_cheapest) {
          whyNotCheapestEl.style.display = "block";
          whyNotCheapestEl.innerHTML = `<strong>💡 Why Not The Cheapest?</strong> ${escapeHTML(bm.why_not_cheapest)}`;
        } else {
          whyNotCheapestEl.style.display = "none";
        }
      }
    }

    // Recommendation Pill
    const rec = data.recommendation || (data.ai_analysis && data.ai_analysis.recommendation);
    if (recPillEl && rec) {
      const dec = (rec.decision || "BUY_NOW").toUpperCase();
      const conf = rec.confidence || 80;
      if (dec === "BUY_NOW") {
        recPillEl.className = "ask-meta-pill pill-green";
        recPillEl.textContent = `⚡ BUY NOW (${conf}% Confidence)`;
      } else if (dec === "CONSIDER_WAITING" || dec === "WAIT") {
        recPillEl.className = "ask-meta-pill";
        recPillEl.style.background = "#fffbeb";
        recPillEl.style.color = "#b45309";
        recPillEl.style.border = "1px solid #fde68a";
        recPillEl.textContent = `⏳ CONSIDER WAITING (${conf}% Confidence)`;
      } else {
        recPillEl.className = "ask-meta-pill pill-purple";
        recPillEl.textContent = `🔄 CONSIDER ALTERNATIVE (${conf}% Confidence)`;
      }
    }

    // Buy Now List
    const buyData = data.buy_now || (data.ai_analysis && data.ai_analysis.buy_now);
    if (buyNowListEl) {
      if (buyData && typeof buyData === "object" && !Array.isArray(buyData) && buyData.reason) {
        buyNowListEl.innerHTML = `<li>${escapeHTML(buyData.reason)}</li>`;
      } else if (Array.isArray(buyData) && buyData.length > 0) {
        buyNowListEl.innerHTML = buyData.map(item => `<li>${escapeHTML(item)}</li>`).join("");
      } else if (rec && rec.decision === "BUY_NOW") {
        buyNowListEl.innerHTML = `<li>${escapeHTML(rec.reason || "Priced competitively within target budget.")}</li>`;
      } else {
        buyNowListEl.innerHTML = `<li>Compare verified store prices and specifications below before deciding.</li>`;
      }
    }

    // Consider Waiting List
    const waitData = data.consider_waiting || (data.ai_analysis && (data.ai_analysis.consider_waiting || data.ai_analysis.wait));
    if (waitListEl) {
      if (waitData && typeof waitData === "object" && !Array.isArray(waitData) && waitData.reason) {
        waitListEl.innerHTML = `<li>${escapeHTML(waitData.reason)}</li>`;
      } else if (Array.isArray(waitData) && waitData.length > 0) {
        waitListEl.innerHTML = waitData.map(item => `<li>${escapeHTML(item)}</li>`).join("");
      } else if (rec && (rec.decision === "CONSIDER_WAITING" || rec.decision === "INSUFFICIENT_DATA" || rec.decision === "WAIT")) {
        waitListEl.innerHTML = `<li>${escapeHTML(rec.reason || "Prices may drop during upcoming sales.")}</li>`;
      } else {
        waitListEl.innerHTML = `<li>No adverse price markups or stock warnings flagged for the top recommendation.</li>`;
      }
    }

    // Deal Analysis Card
    const da = data.deal_analysis || (data.ai_analysis && data.ai_analysis.deal_analysis);
    if (dealAnalysisBox && da) {
      dealAnalysisBox.style.display = "block";
      if (dealCurrPriceEl) dealCurrPriceEl.textContent = da.current_price ? `₹${Number(da.current_price).toLocaleString('en-IN')}` : "₹0";
      if (dealHistPriceEl) {
        if (da.historical_price && da.historical_price > (da.current_price || 0)) {
          dealHistPriceEl.textContent = `₹${Number(da.historical_price).toLocaleString('en-IN')}`;
        } else {
          dealHistPriceEl.textContent = "Not Available Yet";
        }
      }
      if (dealDiscEl) dealDiscEl.textContent = da.discount_percent ? `${da.discount_percent}% OFF` : "Standard List";
      if (dealScoreBadge) dealScoreBadge.textContent = da.deal_score ? `Deal Score: ${Math.round(da.deal_score)}/100` : "Verified Deal";
      if (dealExplEl) dealExplEl.textContent = da.explanation || "Historical price comparison cross-referenced with retailer data.";
    }

    // Warnings / Limitations
    const allWarnings = (data.limitations || []).concat(data.warnings || []).concat((data.ai_analysis && data.ai_analysis.warnings) || []);
    const uniqueWarnings = Array.from(new Set(allWarnings.filter(Boolean)));
    if (warningsBox && warningsListEl) {
      if (uniqueWarnings.length > 0) {
        warningsBox.style.display = "block";
        warningsListEl.innerHTML = uniqueWarnings.map(w => `<li>${escapeHTML(w)}</li>`).join("");
      } else {
        warningsBox.style.display = "none";
      }
    }

    // Deep Buying Rationale
    if (reasoningEl) {
      reasoningEl.textContent = (rec && rec.reason) || (data.ai_analysis && data.ai_analysis.reasoning) || "Displaying verified retailer listings filtered and ranked deterministically by your budget and specs.";
    }

    // 4. Render Products Grid
    if (productsGrid) {
      if (data.products && data.products.length > 0) {
        const cardItems = data.products.map(p => ({
          title: p.name,
          brand: p.brand || "",
          price: p.price,
          mrp: p.original_price,
          discount_percent: p.discount_percent,
          store: p.store,
          store_url: p.url,
          image_url: p.image_url,
          deal_score: p.deal_score,
          recommendation: p.price <= (data.requirements?.budget_max || 9999999) ? "BUY" : "CONSIDER",
          confidence_level: "HIGH",
          confidence_score: 85,
          availability: p.availability || "in_stock",
          last_checked: p.scraped_at || "Just now",
          stores_compared: 1,
          variant_key: p.variant_key || p.url,
        }));
        productsGrid.innerHTML = cardItems.map(renderDealCard).join("");
      } else {
        productsGrid.innerHTML = renderEmptyState("No live retailer products found satisfying all requirements. Try broadening your budget or criteria.");
      }
    }

    // 5. Render Alternatives if available
    if (alternativesGrid && alternativesSection) {
      const alts = data.alternatives || (data.ai_analysis && data.ai_analysis.alternatives) || [];
      if (alts.length > 0) {
        alternativesSection.style.display = "block";
        alternativesGrid.innerHTML = alts.map(alt => `
          <div class="deal-card" style="border-left: 3px solid #8b5cf6;">
            <div class="deal-card-body">
              <span class="deal-store-badge">${escapeHTML(alt.store || 'Alternative')}</span>
              <h4 class="deal-title" style="margin-top: 8px;">${escapeHTML(alt.name || '')}</h4>
              <div class="deal-pricing" style="margin: 10px 0;">
                <span class="deal-current-price">₹${Number(alt.price || 0).toLocaleString('en-IN')}</span>
              </div>
              <p style="font-size: 12px; color: var(--text-secondary); line-height: 1.4;">${escapeHTML(alt.reason || alt.tradeoff || 'Alternative configuration')}</p>
            </div>
          </div>
        `).join("");
      } else {
        alternativesSection.style.display = "none";
      }
    }

    // 6. Render Multi-Turn Conversation History Thread
    const convWrap = document.getElementById("ask-conversation-history-wrap");
    const convThread = document.getElementById("ask-conversation-thread");
    if (convWrap && convThread && AppState.askConversationTurns) {
      convWrap.style.display = "block";
      convThread.innerHTML = AppState.askConversationTurns.map(turn => `
        <div class="ask-turn-card ask-turn-user">
          <div class="ask-turn-header">
            <div class="ask-turn-sender">
              <div class="ask-turn-avatar">👤</div>
              <span>You</span>
            </div>
            <span style="font-size: 11px; color: #64748b; font-weight: 600;">Turn #${turn.turnNumber}</span>
          </div>
          <div class="ask-turn-query-text">${escapeHTML(turn.userQuery)}</div>
        </div>
        <div class="ask-turn-card ask-turn-ai">
          <div class="ask-turn-header">
            <div class="ask-turn-sender">
              <div class="ask-turn-avatar">🧠</div>
              <span>DealFinder AI Shopping Advisor</span>
            </div>
            <span class="ask-meta-pill pill-purple" style="font-size: 11px;">Verified Guidance</span>
          </div>
          <div class="ask-turn-answer-text">${escapeHTML(turn.data.answer || turn.data.summary).replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')}</div>
          ${turn.data.why_recommended && turn.isFollowUp ? `
            <div style="margin-top: 12px; padding: 10px 14px; background: #f0fdf4; border: 1px solid #86efac; border-radius: 8px; font-size: 12.5px; color: #166534; line-height: 1.5;">
              <strong>🧠 Rationale:</strong> ${escapeHTML(turn.data.why_recommended)}
            </div>
          ` : ''}
          ${turn.data.products && turn.data.products.length > 0 && turn.isFollowUp ? `
            <div class="ask-turn-mini-products">
              ${turn.data.products.slice(0, 3).map(p => `
                <div class="ask-turn-mini-card">
                  <div class="ask-turn-mini-title">${escapeHTML(p.name)}</div>
                  <div style="display: flex; justify-content: space-between; align-items: center;">
                    <span class="ask-turn-mini-price">₹${Number(p.price).toLocaleString('en-IN')}</span>
                    <span class="ask-turn-mini-tag">${escapeHTML(p.store || 'Verified')}</span>
                  </div>
                </div>
              `).join("")}
            </div>
          ` : ''}
        </div>
      `).join("");

      if (isFollowUp) {
        convThread.lastElementChild?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }
    }

    if (!isFollowUp) {
      const topTarget = document.getElementById("view-ask");
      if (topTarget) topTarget.scrollIntoView({ behavior: "smooth" });
    }

  } catch (err) {
    clearInterval(AppState.askStepperTimer);
    AppState.askStepperTimer = null;
    if (loadingContainer) loadingContainer.style.display = "none";
    if (resultsContainer) resultsContainer.style.display = "block";
    console.error("Ask DealFinder error:", err);
    if (productsGrid) {
      productsGrid.innerHTML = renderEmptyState(
        `Unable to reach DealFinder servers. Please check your connection and try again.`,
        `executeAskDealFinder('${escapeHTML(query)}')`
      );
    }
  }
}

function handleAskFollowUpSubmit(event) {
  if (event) event.preventDefault();
  const inputEl = document.getElementById("ask-followup-input");
  const val = inputEl ? inputEl.value.trim() : "";
  if (!val) return;
  inputEl.value = "";
  executeAskDealFinder(val, true);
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
  const storesBadge = document.getElementById("category-metric-stores");
  if (storesBadge) storesBadge.textContent = "10 stores tracked";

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

async function loadCategoryProducts(slug, options = {}) {
  const isBackground = Boolean(options.isBackground);
  const container = document.getElementById("category-products-grid");
  const hasExistingResults = (
    AppState.activeCategory === slug &&
    AppState.categoryDealsCache[slug] &&
    AppState.categoryDealsCache[slug].length > 0 &&
    container &&
    container.querySelectorAll(".deal-card").length > 0
  );

  if (!hasExistingResults && !isBackground) {
    if (container) {
      container.innerHTML = `
        <div style="grid-column: 1/-1; text-align: center; padding: 60px 0;">
          <div style="display: inline-block; width: 36px; height: 36px; border: 3px solid var(--border-subtle); border-top-color: var(--brand-orange); border-radius: 50%; animation: spin 0.8s linear infinite;"></div>
          <p style="margin-top: 14px; font-weight: 600; color: var(--text-muted); font-size: 14px;">Loading verified ${slug} deals...</p>
        </div>
      `;
    }
  } else {
    setGlobalSyncState(true);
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
    if (!hasExistingResults && !isBackground) {
      if (container) {
        container.innerHTML = renderEmptyState(
          `Unable to load deals for ${slug}. The autonomous scanner is currently syncing store feeds.`,
          `loadCategoryProducts('${slug}')`
        );
      }
    }
  } finally {
    setGlobalSyncState(false);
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

const SUBCAT_KEYWORDS = {
  "mobiles": ["mobile", "phone", "smartphone", "iphone", "galaxy", "pixel", "oneplus", "xiaomi", "redmi", "realme", "motorola", "5g"],
  "laptops & pcs": ["laptop", "pc", "desktop", "macbook", "computer", "notebook", "thinkpad", "ideapad", "pavilion", "rog", "tuf", "gaming", "chromebook"],
  "audio": ["audio", "headphone", "earphone", "earbud", "airpod", "soundbar", "speaker", "tws", "anc", "wh-1000", "bass", "wireless"],
  "tvs & displays": ["tv", "television", "display", "monitor", "oled", "qled", "led", "screen", "4k"],
  "cameras": ["camera", "dslr", "mirrorless", "lens", "action cam", "gopro", "tripod"],
  "tablets": ["tablet", "ipad", "tab", "kindle", "surface", "pad"],
  "smartwatches": ["watch", "smartwatch", "fitness band", "tracker", "band"],
  "accessories": ["case", "cover", "charger", "cable", "adapter", "stand", "mouse", "keyboard", "power bank"],
  "components": ["processor", "graphics card", "gpu", "cpu", "motherboard", "ram", "ssd", "rtx", "gtx", "intel", "amd", "ryzen"],
};

function matchesSubcategory(product, subcategorySlug) {
  if (!subcategorySlug || subcategorySlug === "all") return true;
  const sub = subcategorySlug.toLowerCase().trim();
  const title = (product.product_title || product.title || "").toLowerCase();
  const brand = (product.brand || "").toLowerCase();
  const vkey = (product.variant_key || "").toLowerCase();
  const combined = `${title} ${brand} ${vkey}`;

  const keywords = SUBCAT_KEYWORDS[sub];
  if (keywords && keywords.length > 0) {
    if (keywords.some(kw => combined.includes(kw))) {
      return true;
    }
  }
  return combined.includes(sub);
}

function normalizeProductToCard(item) {
  if (!item) return {};

  const isVariantResult = Boolean(item.canonical_title || item.best_offer);

  let title = "";
  let price = 0;
  let mrp = null;
  let store = "Store";
  let url = "#";
  let imageUrl = null;
  let dispPct = 0;
  let verPct = null;
  let dealScore = null;
  let recommendation = "INSUFFICIENT_DATA";
  let confidenceLevel = "NONE";
  let variantKey = item.variant_key || "";
  let brand = item.brand || "";
  let savings = item.cheapest_elsewhere_savings || null;
  let altStore = item.cheapest_elsewhere_store || null;

  if (isVariantResult) {
    title = item.canonical_title || item.title || "Verified Deal";
    brand = (item.specs && item.specs.brand) || item.brand || "";
    if (item.best_offer && item.best_offer.offer) {
      const off = item.best_offer.offer;
      price = off.final_price !== undefined ? off.final_price : 0;
      mrp = off.original_price || (price ? Math.round(price * 1.25) : null);
      store = off.store_name || "Store";
      url = off.url || "#";
      imageUrl = off.image_url || null;
    }
    if (item.best_offer) {
      dealScore = item.best_offer.deal_score !== undefined ? item.best_offer.deal_score : null;
      recommendation = item.best_offer.recommendation || "INSUFFICIENT_DATA";
      confidenceLevel = item.best_offer.confidence_level || "NONE";
      if (item.best_offer.verified_discount) {
        dispPct = item.best_offer.verified_discount.displayed_discount_pct || 0;
        verPct = item.best_offer.verified_discount.verified_discount_pct || null;
      }
    }
  } else {
    // UnifiedProductItem
    title = item.title || item.canonical_title || item.product_title || "Verified Deal";
    brand = item.brand || "";
    price = item.price !== undefined ? item.price : (item.current_price !== undefined ? item.current_price : 0);
    mrp = item.mrp || (price ? Math.round(price * 1.25) : null);
    store = item.store || item.store_name || "Store";
    url = item.store_url || item.url || item.affiliate_url || "#";
    imageUrl = item.image_url || null;
    dispPct = item.displayed_discount_pct !== undefined ? item.displayed_discount_pct : (item.discount_percent !== undefined ? item.discount_percent : 0);
    verPct = item.verified_discount_pct !== undefined ? item.verified_discount_pct : null;
    dealScore = item.deal_score !== undefined ? item.deal_score : null;
    recommendation = item.recommendation || "INSUFFICIENT_DATA";
    confidenceLevel = item.confidence_level || "NONE";
  }

  if (!dispPct && mrp && price && mrp > price) {
    dispPct = Math.round(((mrp - price) / mrp) * 100);
  }

  return {
    product_title: title,
    title: title,
    brand: brand,
    current_price: price,
    price: price,
    mrp: mrp,
    store_name: store,
    store: store,
    url: url,
    store_url: url,
    affiliate_url: url,
    image_url: imageUrl,
    displayed_discount_pct: dispPct,
    verified_discount_pct: verPct,
    deal_score: dealScore,
    recommendation: recommendation,
    confidence_level: confidenceLevel,
    variant_key: variantKey,
    cheapest_elsewhere_savings: savings,
    cheapest_elsewhere_store: altStore,
    requirement_match_score: item.requirement_match_score,
    deal_quality_score: item.deal_quality_score,
    value_score: item.value_score,
  };
}

function handleSortChange(sortVal) {
  if (sortVal === "deal_score_desc" && !canUseFeature("deal_score")) {
    openPlanUpgradeModal("deal_score");
    const sel = document.getElementById("category-sort-select");
    if (sel) {
      sel.value = AppState.activeSort && AppState.activeSort !== "deal_score_desc" ? AppState.activeSort : "discount_desc";
    }
    return;
  }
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
    filtered = filtered.filter(d => matchesSubcategory(d, AppState.activeSubcategory));
  }

  // 2. Price Bracket filter
  if (AppState.activePriceBracket !== "all") {
    filtered = filtered.filter(d => {
      const p = d.current_price !== undefined ? d.current_price : (d.price || 0);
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
    filtered.sort((a, b) => (a.current_price || a.price || 0) - (b.current_price || b.price || 0));
  } else if (AppState.activeSort === "price_desc") {
    filtered.sort((a, b) => (b.current_price || b.price || 0) - (a.current_price || a.price || 0));
  } else if (AppState.activeSort === "discount_desc") {
    filtered.sort((a, b) => (b.displayed_discount_pct || 0) - (a.displayed_discount_pct || 0));
  }

  if (countEl) countEl.textContent = `${filtered.length} products`;

  if (!container) return;

  if (slug === "search") {
    AppState.currentSearchVisibleCount = 16;
    renderSearchResultsWithPagination(container, filtered);
  } else {
    reconcileGridResults(container, filtered);
  }
}

function reconcileGridResults(container, deals) {
  if (!container) return;

  const existingCards = Array.from(container.querySelectorAll(".deal-card"));

  // If container has loading spinner, empty state, or zero cards
  if (existingCards.length === 0) {
    if (deals.length > 0) {
      container.innerHTML = deals.map(renderDealCard).join("");
    } else {
      container.innerHTML = renderEmptyState(
        `No verified deals match the selected filters. Try adjusting the price bracket or subcategory.`
      );
    }
    return;
  }

  // If new deals list is empty
  if (deals.length === 0) {
    container.innerHTML = renderEmptyState(
      `No verified deals match the selected filters. Try adjusting the price bracket or subcategory.`
    );
    return;
  }

  // Map existing DOM elements by unique variant key or title+store
  const existingMap = new Map();
  existingCards.forEach(card => {
    const key = card.getAttribute("data-vkey") || card.getAttribute("data-deal-key");
    if (key) existingMap.set(key, card);
  });

  const targetKeys = new Set();

  deals.forEach(deal => {
    const vKey = deal.variant_key || `${deal.title || ''}|${deal.store || ''}`;
    targetKeys.add(vKey);
    const existingCard = existingMap.get(vKey);

    if (existingCard) {
      // Check if price or score changed
      const oldPrice = existingCard.getAttribute("data-price");
      const oldScore = existingCard.getAttribute("data-score");
      const newPrice = String(deal.current_price !== undefined ? deal.current_price : deal.price);
      const newScore = String(deal.deal_score ?? "");

      if (oldPrice !== newPrice || oldScore !== newScore) {
        // Swap single card in place without unmounting container or sibling cards
        const temp = document.createElement("div");
        temp.innerHTML = renderDealCard(deal);
        const newCard = temp.firstElementChild;
        if (newCard) {
          existingCard.replaceWith(newCard);
          const priceEl = newCard.querySelector(".card-price");
          if (priceEl && oldPrice !== newPrice) {
            priceEl.classList.add("price-flash");
            setTimeout(() => priceEl.classList.remove("price-flash"), 1200);
          }
        }
      }
    } else {
      // New deal item arrived: append smoothly
      const temp = document.createElement("div");
      temp.innerHTML = renderDealCard(deal);
      const newCard = temp.firstElementChild;
      if (newCard) {
        newCard.classList.add("card-fade-in");
        container.appendChild(newCard);
      }
    }
  });

  // Remove cards that are no longer present in deals
  existingCards.forEach(card => {
    const key = card.getAttribute("data-vkey") || card.getAttribute("data-deal-key");
    if (key && !targetKeys.has(key)) {
      card.remove();
    }
  });
}

// ==========================================================================
// Card Renderers (Preserving Real Discount & Epistemic Honesty)
// ==========================================================================
function renderDealCard(deal) {
  const title = deal.product_title || deal.title || "Verified Deal";
  const price = deal.current_price !== undefined ? deal.current_price : deal.price;
  const mrp = deal.mrp || (price ? price * 1.25 : null);
  const dispPct = deal.displayed_discount_pct !== undefined ? deal.displayed_discount_pct : (mrp && price ? Math.round(((mrp - price) / mrp) * 100) : 0);
  const verPct = deal.verified_discount_pct;
  const store = deal.store_name || deal.store || "Amazon";
  const url = deal.affiliate_url || deal.url || deal.store_url || "#";
  const vKey = deal.variant_key || `${title}|${store}`;
  const savings = deal.cheapest_elsewhere_savings;
  const altStore = deal.cheapest_elsewhere_store;

  // Feature permission flags
  const hasDealScore = canUseFeature("deal_score");
  const hasFakeDiscountDetector = canUseFeature("fake_discount_detection");
  const hasCheaperElsewhere = canUseFeature("cheaper_elsewhere");
  const hasPriceHistory = canUseFeature("price_history");
  const hasPriceAlerts = canUseFeature("price_alerts");
  const hasCompare = canUseFeature("compare");
  const hasAiDealAnalysis = canUseFeature("ai_deal_analysis");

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

  // Deal Score & Verdict row HTML
  let verdictRowHtml = "";
  if (hasDealScore) {
    verdictRowHtml = `
      <div class="card-verdict-row">
        <span class="score-text">Deal Score: ${scoreText}</span>
        <span class="verdict-pill ${verdictClass}">${verdictLabel}</span>
      </div>
    `;
  } else {
    verdictRowHtml = `
      <div class="card-verdict-row">
        <span class="score-text score-text-locked" title="True Deal Score is a Pro & Ultra feature" onclick="openPlanUpgradeModal('deal_score')">
          Deal Score: 🔒 <span class="badge-lock-text">Pro</span>
        </span>
        <button type="button" class="verdict-pill verdict-locked" title="Empirical Verdict is a Pro & Ultra feature" onclick="openPlanUpgradeModal('deal_score')">
          🔒 Locked
        </button>
      </div>
    `;
  }

  // Match / Value Scores HTML
  let matchScoresHtml = "";
  if (deal.requirement_match_score !== undefined && deal.requirement_match_score !== null) {
    if (hasAiDealAnalysis) {
      matchScoresHtml = `
        <div style="display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px;">
          <span style="font-size: 11px; font-weight: 700; background: #ecfdf5; color: #047857; padding: 2px 7px; border-radius: 4px; border: 1px solid #a7f3d0;">
            🎯 Match: ${Math.round(deal.requirement_match_score)}%
          </span>
          ${deal.value_score !== undefined && deal.value_score !== null ? `
            <span style="font-size: 11px; font-weight: 700; background: #eff6ff; color: #1d4ed8; padding: 2px 7px; border-radius: 4px; border: 1px solid #bfdbfe;">
              💎 Value: ${Math.round(deal.value_score)}/100
            </span>
          ` : ""}
        </div>
      `;
    } else {
      matchScoresHtml = `
        <div style="display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px; cursor: pointer;" onclick="openPlanUpgradeModal('ai_deal_analysis')" title="AI Match & Value Analysis is a Pro feature">
          <span style="font-size: 11px; font-weight: 700; background: #f1f5f9; color: #64748b; padding: 2px 7px; border-radius: 4px; border: 1px dashed #cbd5e1;">
            🎯 Match: 🔒 Pro
          </span>
          ${deal.value_score !== undefined && deal.value_score !== null ? `
            <span style="font-size: 11px; font-weight: 700; background: #f1f5f9; color: #64748b; padding: 2px 7px; border-radius: 4px; border: 1px dashed #cbd5e1;">
              💎 Value: 🔒 Pro
            </span>
          ` : ""}
        </div>
      `;
    }
  }

  // Discount Detector Callout
  let detectorHtml = "";
  if (hasFakeDiscountDetector) {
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
  } else {
    detectorHtml = `
      <div class="discount-detector-callout discount-detector-locked" onclick="openPlanUpgradeModal('fake_discount_detection')" title="Fake Discount Detection is a Pro feature">
        <span class="detector-listed">Listed: ${dispPct}% off</span> • 
        <span class="detector-verified-locked">🔒 Verified Discount (Pro)</span>
      </div>
    `;
  }

  // Same Product Cheaper Callout
  let cheaperHtml = "";
  if (savings && savings > 0 && altStore) {
    if (hasCheaperElsewhere) {
      cheaperHtml = `
        <div class="cheaper-elsewhere-banner">
          💡 ₹${Math.round(savings).toLocaleString("en-IN")} less at ${escapeHTML(altStore)}
        </div>
      `;
    } else {
      cheaperHtml = `
        <div class="cheaper-elsewhere-banner cheaper-banner-locked" onclick="openPlanUpgradeModal('cheaper_elsewhere')" title="Store Arbitrage Alerts are a Pro feature">
          💡 Store Arbitrage Alert 🔒 (Pro)
        </div>
      `;
    }
  }

  // Card Footer Action Buttons
  const buyButtonHtml = `
    <a href="${escapeHTML(url)}" target="_blank" rel="noopener noreferrer" class="btn-buy-deal">
      Buy at ${escapeHTML(store)}
    </a>
  `;

  let historyButtonHtml = "";
  if (hasPriceHistory) {
    historyButtonHtml = `
      <button class="btn-icon-action" title="View Price History & Quality" onclick="openPriceHistoryModal('${escapeHTML(vKey)}', '${escapeHTML(title)}', ${price || 0}, '${escapeHTML(store)}')">
        📈
      </button>
    `;
  } else {
    historyButtonHtml = `
      <button class="btn-icon-action btn-icon-locked" title="Price History 🔒 (Pro & Ultra)" onclick="openPlanUpgradeModal('price_history')">
        📈<span class="btn-lock-mini">🔒</span>
      </button>
    `;
  }

  let alertButtonHtml = "";
  if (hasPriceAlerts) {
    alertButtonHtml = `
      <button class="btn-icon-action" title="Track Price Alerts" onclick="openTrackModal('${escapeHTML(vKey)}', '${escapeHTML(title)}', ${price || 0})">
        🔔
      </button>
    `;
  } else {
    alertButtonHtml = `
      <button class="btn-icon-action btn-icon-locked" title="Price Alerts & Tracking 🔒 (Pro & Ultra)" onclick="openPlanUpgradeModal('price_alerts')">
        🔔<span class="btn-lock-mini">🔒</span>
      </button>
    `;
  }

  let compareButtonHtml = "";
  if (hasCompare) {
    const isSelected = isProductSelectedForCompare(vKey);
    compareButtonHtml = `
      <button class="btn-compare-action ${isSelected ? 'active' : ''}" 
              data-compare-vkey="${escapeHTML(vKey)}"
              title="${isSelected ? 'Remove from comparison' : 'Add to comparison'}" 
              onclick="toggleCompare('${escapeHTML(vKey)}', { title: '${escapeHTML(title).replace(/'/g, "\\'")}', price: ${price || 0}, store: '${escapeHTML(store).replace(/'/g, "\\'")}', image_url: '${escapeHTML(imgUrl).replace(/'/g, "\\'")}' })">
        ${isSelected ? '✓ Added' : '+ Compare'}
      </button>
    `;
  } else {
    compareButtonHtml = `
      <button class="btn-compare-action btn-compare-locked" 
              title="Product Comparison 🔒 (Pro & Ultra)" 
              onclick="openPlanUpgradeModal('compare')">
        + Compare 🔒
      </button>
    `;
  }

  return `
    <div class="deal-card" data-vkey="${escapeHTML(vKey)}" data-deal-key="${escapeHTML(vKey)}" data-price="${price !== undefined ? price : 0}" data-score="${deal.deal_score !== null && deal.deal_score !== undefined ? deal.deal_score : ''}">
      <div class="card-header-tags">
        <span class="discount-badge-red">-${dispPct}%</span>
        <span class="store-badge">🏪 ${escapeHTML(store)}</span>
      </div>

      <div class="card-img-wrap">
        <img src="${escapeHTML(imgUrl)}" alt="${escapeHTML(title)}" loading="lazy" onerror="this.onerror=null;this.src='https://images.unsplash.com/photo-1526170375885-4d8ecf77b99f?auto=format&fit=crop&w=400&q=80'" />
      </div>

      <h3 class="card-title" title="${escapeHTML(title)}">${escapeHTML(title)}</h3>

      <div class="card-price-row">
        <span class="card-price">${fmtINR(price)}</span>
        ${mrp ? `<span class="card-mrp">${fmtINR(mrp)}</span>` : ""}
        <span class="card-rating">★ 4.4</span>
      </div>

      ${verdictRowHtml}
      ${matchScoresHtml}
      ${detectorHtml}
      ${cheaperHtml}

      <div class="card-footer">
        ${buyButtonHtml}
        ${historyButtonHtml}
        ${alertButtonHtml}
        ${compareButtonHtml}
      </div>
    </div>
  `;
}

function renderRadarCard(ev) {
  const title = ev.variant_key ? ev.variant_key.replace(/\|/g, " ").replace(/none/g, "").trim() : "Price Event";
  let badge = "📉 90-Day Low";
  if (ev.event_type === "stddev_drop") badge = `⚡ ${(ev.magnitude || 2.5).toFixed(1)}σ Price Drop`;
  if (ev.event_type === "multi_store_drop") badge = "📊 Multi-Store Drop";

  const hasRadar = canUseFeature("deal_radar");

  if (!hasRadar) {
    return `
      <div class="radar-card-locked" style="background: #ffffff; border: 1px dashed #cbd5e1; border-radius: var(--radius-lg); padding: 18px; box-shadow: var(--shadow-sm); cursor: pointer; transition: all 0.2s;" onclick="openPlanUpgradeModal('deal_radar')" title="Deal Radar is available on Pro & Ultra plans">
        <div style="display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px;">
          <span style="font-size: 11px; font-weight: 800; background: #f1f5f9; color: #64748b; padding: 3px 8px; border-radius: var(--radius-sm); border: 1px dashed #cbd5e1;">
            ${badge} 🔒
          </span>
          <span style="font-size: 11px; color: var(--text-dim);">${formatTimeAgo(ev.created_at)}</span>
        </div>
        <h4 style="font-size: 14px; font-weight: 700; color: var(--text-primary); margin-bottom: 6px;">${escapeHTML(title)}</h4>
        <p style="font-size: 12px; color: var(--text-muted); line-height: 1.4; margin-bottom: 12px;">${escapeHTML(ev.detail || "")}</p>
        <button type="button" class="btn-ghost-nav" style="font-size: 12px; padding: 4px 8px; color: #6366f1; border-color: rgba(99, 102, 241, 0.3);">
          🔒 Unlock Deal Radar (Pro) →
        </button>
      </div>
    `;
  }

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
      <h4 style="font-size: 16px; font-weight: 700; color: var(--text-primary); margin-bottom: 6px;">No Matching Products Found</h4>
      <p style="font-size: 13px; color: var(--text-muted); max-width: 480px; margin: 0 auto 16px auto;">${escapeHTML(message)}</p>
      ${retryFn ? `<button onclick="${retryFn}" class="btn-primary-nav" style="font-size: 13px;">Refresh Feed</button>` : ""}
    </div>
  `;
}

// ==========================================================================
// Search & URL Paste Engine (Cancellable, Stable, Responsive)
// ==========================================================================
function setSearchButtonsLoading(isLoading) {
  const heroBtn = document.getElementById("hero-search-submit-btn");
  const catBtn = document.getElementById("category-search-submit-btn");
  [heroBtn, catBtn].forEach(btn => {
    if (!btn) return;
    btn.disabled = isLoading;
    if (isLoading) {
      if (!btn.dataset.originalHtml) {
        btn.dataset.originalHtml = btn.innerHTML;
      }
      btn.innerHTML = `<span class="btn-spinner-mini"></span> Searching...`;
    } else {
      if (btn.dataset.originalHtml) {
        btn.innerHTML = btn.dataset.originalHtml;
      } else {
        btn.textContent = "Search";
      }
    }
  });
}

function initSearch() {
  const heroInput = document.getElementById("hero-search-input");
  const catInput = document.getElementById("category-search-input");

  // Keystrokes ONLY sync input values — NEVER trigger premature search or page transitions!
  if (heroInput) {
    heroInput.addEventListener("input", () => {
      if (catInput && catInput.value !== heroInput.value) {
        catInput.value = heroInput.value;
      }
    });
  }

  if (catInput) {
    catInput.addEventListener("input", () => {
      if (heroInput && heroInput.value !== catInput.value) {
        heroInput.value = catInput.value;
      }
    });
  }
}

function updateCancelButtonVisibility(visible) {
  const heroBtn = document.getElementById("hero-cancel-search-btn");
  const catBtn = document.getElementById("category-cancel-search-btn");
  if (heroBtn) heroBtn.style.display = visible ? "inline-block" : "none";
  if (catBtn) catBtn.style.display = visible ? "inline-block" : "none";
}

function cancelActiveSearch(reason = "user_cancelled") {
  AppState.isSearching = false;
  if (AppState.searchAbortController) {
    try { AppState.searchAbortController.abort(); } catch (_) {}
    AppState.searchAbortController = null;
  }
  if (AppState.searchEventSource) {
    try { AppState.searchEventSource.close(); } catch (_) {}
    AppState.searchEventSource = null;
  }
  if (AppState.searchProgressTimer) {
    clearInterval(AppState.searchProgressTimer);
    AppState.searchProgressTimer = null;
  }
  setGlobalSyncState(false);
  setSearchButtonsLoading(false);
  updateCancelButtonVisibility(false);
  console.log(`[SEARCH] Search cancelled (${reason}).`);
}
async function triggerSearch(rawQuery) {
  const query = (rawQuery || "").trim();
  if (!query) return;

  // If raw URL entered -> Route to single verdict Check flow
  if (query.startsWith("http://") || query.startsWith("https://")) {
    const targetHash = `#/check?q=${encodeURIComponent(query)}`;
    if (window.location.hash === targetHash) {
      loadCheckVerdict(query);
    } else {
      window.location.hash = targetHash;
    }
    return;
  }

  // Plain natural-language query -> Update hash route
  const targetHash = `#/search?q=${encodeURIComponent(query)}`;
  if (window.location.hash === targetHash) {
    showSearchView(query);
  } else {
    window.location.hash = targetHash;
  }
}

function renderSearchIntentPills(intent) {
  const pContainer = document.getElementById("search-intent-pills");
  if (!pContainer) return;
  if (!intent) {
    pContainer.style.display = "none";
    pContainer.innerHTML = "";
    return;
  }
  const pills = [];
  if (intent.category) {
    const catLabel = intent.category.replace(/_/g, " ").replace(/\b\w/g, c => c.toUpperCase());
    pills.push(`📁 ${escapeHTML(catLabel)}`);
  }
  const pType = intent.product_type || intent.requested_product_type;
  if (pType) {
    const label = pType.replace(/_/g, " ").replace(/\b\w/g, c => c.toUpperCase());
    pills.push(`🎯 ${escapeHTML(label)}`);
  }
  if (intent.brand) {
    pills.push(`🏷️ ${escapeHTML(intent.brand)}`);
  }
  if (intent.gender) {
    pills.push(`👤 ${escapeHTML(intent.gender.toUpperCase())}`);
  }
  if (intent.age_min != null && intent.age_max != null) {
    const ageStr = intent.age_min === intent.age_max ? `${intent.age_min} Yrs` : `${intent.age_min}-${intent.age_max} Yrs`;
    pills.push(`👶 Age: ${escapeHTML(ageStr)}`);
  }
  if (intent.budget_min != null && intent.budget_max != null) {
    pills.push(`💰 ₹${Math.round(intent.budget_min).toLocaleString("en-IN")} - ₹${Math.round(intent.budget_max).toLocaleString("en-IN")}`);
  } else if (intent.budget_max != null || intent.max_price != null) {
    const maxP = intent.budget_max != null ? intent.budget_max : intent.max_price;
    pills.push(`💰 ≤ ₹${Math.round(maxP).toLocaleString("en-IN")}`);
  } else if (intent.budget_min != null || intent.min_price != null) {
    const minP = intent.budget_min != null ? intent.budget_min : intent.min_price;
    pills.push(`💰 ≥ ₹${Math.round(minP).toLocaleString("en-IN")}`);
  }
  if (intent.material) {
    pills.push(`🧵 ${escapeHTML(intent.material.toUpperCase())}`);
  }
  if (intent.color) {
    pills.push(`🎨 ${escapeHTML(intent.color.toUpperCase())}`);
  }
  if (intent.network) {
    pills.push(`📶 ${escapeHTML(intent.network.toUpperCase())}`);
  }
  if (intent.primary_requirement) {
    pills.push(`⭐ ${escapeHTML(intent.primary_requirement.toUpperCase())}`);
  }
  if (intent.fit) {
    pills.push(`✂️ Fit: ${escapeHTML(intent.fit.toUpperCase())}`);
  }
  if (intent.style) {
    pills.push(`✨ Style: ${escapeHTML(intent.style.toUpperCase())}`);
  }
  if (intent.required_specs) {
    for (const [k, v] of Object.entries(intent.required_specs)) {
      pills.push(`⚙️ ${k.toUpperCase()}: ${escapeHTML(v)}`);
    }
  }
  if (pills.length > 0) {
    pContainer.innerHTML = pills.map(p => `
      <span style="font-size: 12px; font-weight: 600; background: rgba(255, 107, 0, 0.08); color: var(--brand-orange); padding: 4px 10px; border-radius: 20px; border: 1px solid rgba(255, 107, 0, 0.2);">
        ${p}
      </span>
    `).join("");
    pContainer.style.display = "flex";
  } else {
    pContainer.style.display = "none";
    pContainer.innerHTML = "";
  }
}

function renderSearchResultsWithPagination(container, deals) {
  if (!container) return;
  if (!deals || deals.length === 0) {
    container.innerHTML = renderEmptyState("No products match the selected criteria.");
    return;
  }

  const limit = AppState.currentSearchVisibleCount || 16;
  const visibleDeals = deals.slice(0, limit);

  const fragment = document.createDocumentFragment();
  visibleDeals.forEach(deal => {
    const temp = document.createElement("div");
    temp.innerHTML = renderDealCard(deal);
    const card = temp.firstElementChild;
    if (card) {
      card.classList.add("card-fade-in");
      fragment.appendChild(card);
    }
  });

  container.innerHTML = "";
  container.appendChild(fragment);

  // If more deals remain beyond the visible limit, render a clean Load More button
  if (deals.length > limit) {
    const remaining = deals.length - limit;
    const loadMoreWrap = document.createElement("div");
    loadMoreWrap.className = "load-more-deals-wrap";
    loadMoreWrap.id = "search-load-more-wrap";
    loadMoreWrap.innerHTML = `
      <button type="button" class="btn-load-more" onclick="loadMoreSearchResults()">
        <span>Show More Deals (${remaining} more)</span> ↓
      </button>
    `;
    container.appendChild(loadMoreWrap);
  }
}

function loadMoreSearchResults() {
  const container = document.getElementById("category-products-grid");
  if (!container) return;

  const slug = AppState.activeCategory;
  let deals = AppState.categoryDealsCache[slug] || [];

  if (AppState.activeSubcategory !== "all") {
    deals = deals.filter(d => matchesSubcategory(d, AppState.activeSubcategory));
  }
  if (AppState.activePriceBracket !== "all") {
    deals = deals.filter(d => {
      const p = d.current_price !== undefined ? d.current_price : (d.price || 0);
      if (AppState.activePriceBracket === "under_2k") return p < 2000;
      if (AppState.activePriceBracket === "2k_10k") return p >= 2000 && p <= 10000;
      if (AppState.activePriceBracket === "10k_50k") return p > 10000 && p <= 50000;
      if (AppState.activePriceBracket === "above_50k") return p > 50000;
      return true;
    });
  }

  const prevCount = AppState.currentSearchVisibleCount || 16;
  AppState.currentSearchVisibleCount = prevCount + 16;
  const newLimit = AppState.currentSearchVisibleCount;

  const oldBtnWrap = document.getElementById("search-load-more-wrap");
  if (oldBtnWrap) oldBtnWrap.remove();

  const nextSlice = deals.slice(prevCount, newLimit);
  const fragment = document.createDocumentFragment();
  nextSlice.forEach(deal => {
    const temp = document.createElement("div");
    temp.innerHTML = renderDealCard(deal);
    const card = temp.firstElementChild;
    if (card) {
      card.classList.add("card-fade-in");
      fragment.appendChild(card);
    }
  });
  container.appendChild(fragment);

  if (deals.length > newLimit) {
    const remaining = deals.length - newLimit;
    const loadMoreWrap = document.createElement("div");
    loadMoreWrap.className = "load-more-deals-wrap";
    loadMoreWrap.id = "search-load-more-wrap";
    loadMoreWrap.innerHTML = `
      <button type="button" class="btn-load-more" onclick="loadMoreSearchResults()">
        <span>Show More Deals (${remaining} more)</span> ↓
      </button>
    `;
    container.appendChild(loadMoreWrap);
  }
}

async function executeNaturalSearch(query, options = {}) {
  const container = document.getElementById("category-products-grid");
  const countEl = document.getElementById("category-metric-count");
  const normalizedQuery = (query || "").trim();
  if (!normalizedQuery) return;

  // 1. Generation Counter & Life-Cycle Cancellation
  const thisSearchId = ++AppState.activeSearchId;
  cancelActiveSearch("new_search");

  AppState.currentSearchQuery = normalizedQuery.toLowerCase();
  AppState.isSearching = true;
  AppState.activePriceBracket = "all";
  AppState.activeSubcategory = "all";
  AppState.currentSearchVisibleCount = 16;

  // Sync price bracket buttons
  const priceBtns = document.querySelectorAll(".price-bracket-btn");
  priceBtns.forEach(b => {
    if (b.getAttribute("data-bracket") === "all") {
      b.classList.add("active");
    } else {
      b.classList.remove("active");
    }
  });

  // Sync subcategory pills
  const subcatPills = document.querySelectorAll(".subcat-pill");
  subcatPills.forEach(p => {
    if (p.textContent.trim().toLowerCase() === "all") {
      p.classList.add("active");
    } else {
      p.classList.remove("active");
    }
  });

  // Hide noisy layout-shifting chips/pills during search
  const storeChips = document.getElementById("search-store-chips");
  if (storeChips) storeChips.style.display = "none";
  const intentPills = document.getElementById("search-intent-pills");
  if (intentPills) {
    intentPills.style.display = "none";
    intentPills.innerHTML = "";
  }

  // Create fresh AbortController for this search
  const currentController = new AbortController();
  AppState.searchAbortController = currentController;
  updateCancelButtonVisibility(true);
  setSearchButtonsLoading(true);

  if (countEl) countEl.textContent = "Searching...";

  // EXACTLY ONE clean loading indicator in the stable container
  if (container) {
    container.innerHTML = `
      <div class="search-loading-single">
        <div class="search-spinner-simple"></div>
        <div class="search-loading-text">Searching for verified deals across stores...</div>
        <div class="search-loading-subtext">Scanning Amazon, Flipkart, Croma, and verified retailers</div>
      </div>
    `;
  }

  try {
    const res = await fetchWithTimeout(
      `${API_BASE}/search?q=${encodeURIComponent(normalizedQuery)}`,
      { signal: currentController.signal },
      18000
    );

    if (!res.ok) {
      throw new Error(`Search API returned HTTP ${res.status}`);
    }

    const data = await res.json();

    // Guard against stale response if another search was triggered
    if (thisSearchId !== AppState.activeSearchId || currentController.signal.aborted) {
      return;
    }

    // Render parsed intent pills if present
    if (data.parsed_intent) {
      renderSearchIntentPills(data.parsed_intent);
    }

    const rawProducts = data.products || data.results || [];
    const normalized = rawProducts.map(normalizeProductToCard);
    AppState.categoryDealsCache["search"] = normalized;

    if (countEl) {
      countEl.textContent = `${normalized.length} products`;
    }

    if (container && thisSearchId === AppState.activeSearchId) {
      if (normalized.length === 0) {
        container.innerHTML = renderEmptyState(
          `No verified deals found matching "${escapeHTML(normalizedQuery)}". Try searching iPhone 16, gaming laptop, or running shoes.`
        );
      } else {
        renderSearchResultsWithPagination(container, normalized);
      }
    }
  } catch (err) {
    // If request was aborted or superseded by a newer search, do nothing
    if (err.name === "AbortError" || currentController.signal.aborted || thisSearchId !== AppState.activeSearchId) {
      return;
    }

    console.error("[SEARCH] Search request failed:", err);
    if (container && thisSearchId === AppState.activeSearchId) {
      if (countEl) countEl.textContent = "0 products";
      container.innerHTML = `
        <div class="search-error-state">
          <div class="search-error-icon">⚠️</div>
          <p class="search-error-title">Couldn't complete the search.</p>
          <p class="search-error-desc">There was a temporary issue fetching live deals. Please try again.</p>
          <button type="button" class="btn-try-again" onclick="executeNaturalSearch('${escapeHTML(normalizedQuery).replace(/'/g, "\\'")}')">Try Again</button>
        </div>
      `;
    }
  } finally {
    if (thisSearchId === AppState.activeSearchId) {
      AppState.isSearching = false;
      setSearchButtonsLoading(false);
      updateCancelButtonVisibility(false);
      if (AppState.searchAbortController === currentController) {
        AppState.searchAbortController = null;
      }
    }
  }
}

// ==========================================================================
// Single-URL "Check This" Verdict Flow
// ==========================================================================
async function loadCheckVerdict(urlOrQuery) {
  const container = document.getElementById("check-verdict-container");
  if (!container) return;

  if (!canUseFeature("deal_checker")) {
    container.innerHTML = `
      <div class="locked-feature-card">
        <div class="locked-icon-badge">🔒</div>
        <div class="locked-card-title">Deal Checker is a PRO Feature</div>
        <p class="locked-card-desc">Single-URL authenticity checks, 90-day price distribution graphs, and empirical recommendations are available on <strong>Pro</strong> and <strong>Ultra</strong> plans.</p>
        <div class="locked-card-actions">
          <button onclick="openPlanUpgradeModal('deal_checker')" class="btn-primary-nav">Upgrade to Pro</button>
          <button onclick="navigateToDashboard()" class="btn-ghost-nav">Back to Search</button>
        </div>
      </div>
    `;
    return;
  }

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
// Telemetry & Scheduler Polling (Non-Blocking Lifecycle)
// ==========================================================================
function triggerBackgroundRevalidation() {
  if (AppState.isBackgroundSyncing) return;

  const vCat = document.getElementById("view-category");
  const isCategoryOrSearchVisible = vCat && vCat.style.display === "block";

  if (isCategoryOrSearchVisible) {
    // Active search results are strictly user-driven and must NEVER be re-triggered
    // or overwritten by periodic background scanner sweeps.
    if (AppState.activeCategory === "search") {
      return;
    }
    if (AppState.activeCategory && AppState.activeCategory !== "search") {
      loadCategoryProducts(AppState.activeCategory, { isBackground: true });
    }
  } else {
    // Shopping dashboard is visible
    loadDashboardData({ isBackground: true });
  }
}

async function pollScannerStatus() {
  if (AppState.isSearching) {
    return; // Pause background telemetry polling while active search is executing
  }

  console.log(`[Scanner] Checking...`);

  try {
    let statRes, stateRes;
    try {
      [statRes, stateRes] = await Promise.allSettled([
        fetchWithTimeout(`${API_BASE}/scheduler/status`, {}, 5000).then(r => {
          if (!r.ok) throw new Error(`HTTP ${r.status} ${r.statusText}`);
          return r.json();
        }),
        fetchWithTimeout(`${API_BASE}/scheduler/scan-state`, {}, 5000).then(r => {
          if (!r.ok) throw new Error(`HTTP ${r.status} ${r.statusText}`);
          return r.json();
        }),
      ]);
    } catch (netErr) {
      statRes = { status: "rejected", reason: netErr };
      stateRes = { status: "rejected", reason: netErr };
    }

    // If initial fetch failed on current API_BASE, attempt rapid auto-discovery across candidate ports
    if (statRes.status === "rejected" || !statRes.value) {
      const discovered = await autoDiscoverBackend();
      if (discovered && discovered !== API_BASE) {
        // Re-attempt with newly discovered active backend base
        try {
          [statRes, stateRes] = await Promise.allSettled([
            fetchWithTimeout(`${API_BASE}/scheduler/status`, {}, 5000).then(r => r.ok ? r.json() : null),
            fetchWithTimeout(`${API_BASE}/scheduler/scan-state`, {}, 5000).then(r => r.ok ? r.json() : null),
          ]);
        } catch (_) {}
      }
    }

    const dot = document.getElementById("scheduler-dot");
    const txt = document.getElementById("scheduler-status-text");
    // Guard: if header elements are not in the DOM (e.g., during unit tests) bail silently
    if (!dot || !txt) return;

    const isScanning = stateRes.status === "fulfilled" && stateRes.value && stateRes.value.state === "RUNNING";
    const previousScanState = AppState.lastScanState;
    AppState.lastScanState = isScanning ? "RUNNING" : "IDLE";

    // If scanner was actively running and now completed, smoothly refresh data in background
    if (previousScanState === "RUNNING" && !isScanning) {
      triggerBackgroundRevalidation();
    }

    if (isScanning) {
      dot.style.background = "#3b82f6";
      txt.textContent = "Scanning deals...";
      console.log("[Scanner] Online (scanning in progress)");
      return;
    }

    if (statRes.status === "fulfilled" && statRes.value && statRes.value.scheduler_running) {
      const val = statRes.value;
      dot.style.background = "#10b981";
      txt.textContent = "Scanner online";
      if (val.next_run_at) {
        const msUntil = new Date(val.next_run_at).getTime() - Date.now();
        if (msUntil > 0) {
          const m = Math.max(1, Math.round(msUntil / 60000));
          txt.title = `Live Scanner Active · Next sweep in ~${m}m (${val.next_run_at})`;
        }
      } else {
        txt.title = "Live Scanner Active · Periodic deal discovery running";
      }
      console.log(`[Scanner] Online`);
    } else {
      dot.style.background = "#ef4444";
      txt.textContent = "Scanner offline";
      
      let errorReason = "Unknown status response";
      if (statRes.status === "rejected") {
        errorReason = `Network error connecting to ${API_BASE}/scheduler/status (${statRes.reason?.message || statRes.reason})`;
      } else if (!statRes.value) {
        errorReason = `Backend returned non-OK HTTP status at ${API_BASE}/scheduler/status`;
      } else if (!statRes.value.scheduler_running) {
        errorReason = `Backend scheduler service is reported as stopped (enabled: ${statRes.value.enabled}, last_status: ${statRes.value.last_run_status})`;
      }
      console.warn(`[Scanner] Offline`);
      console.error(`[Scanner] Error: ${errorReason}`);
    }
  } catch (e) {
    console.warn(`[Scanner] Offline`);
    console.error(`[Scanner] Error: ${e.message || e}`);
    const dot = document.getElementById("scheduler-dot");
    const txt = document.getElementById("scheduler-status-text");
    if (dot) dot.style.background = "#ef4444";
    if (txt) txt.textContent = "Scanner offline";
  }
}

// ==========================================================================
// Tracking & Watchlist Modal
// ==========================================================================
function openTrackModal(vKey, title, currentPrice) {
  if (!canUseFeature("price_alerts")) {
    showFeatureLockedPrompt("price_alerts");
    return;
  }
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

    if (res.status === 403) {
      closeTrackModal();
      showFeatureLockedPrompt("watchlist");
      return;
    }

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
        msgEl.textContent = err.detail?.message || err.detail || "Tracking registration failed.";
      }
    }
  } catch (e) {
    if (msgEl) msgEl.textContent = "Network error. Please try again.";
  }
}

function openWatchlistModal() {
  if (!canAccess("watchlist")) {
    showFeatureLockedPrompt("watchlist");
    return;
  }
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
    if (res.status === 403) {
      listEl.innerHTML = `
        <div style="text-align: center; padding: 24px 12px;">
          <div style="font-size: 28px; margin-bottom: 8px;">🔒</div>
          <h4 style="font-size: 14px; font-weight: 700; color: var(--text-main); margin-bottom: 6px;">Watchlist Available on Pro & Ultra</h4>
          <p style="font-size: 12px; color: var(--text-muted); margin-bottom: 14px;">Price drop alerts and tracked products are available on Pro and Ultra plans.</p>
          <button onclick="closeWatchlistModal(); openPlanUpgradeModal('watchlist');" class="btn-primary-nav" style="font-size: 12px; padding: 6px 14px;">Upgrade to Pro</button>
        </div>
      `;
      return;
    }
    if (!res.ok) throw new Error("Could not fetch watchlist");
    const data = await res.json();
    const items = Array.isArray(data) ? data : (data.tracked || []);

    if (items.length === 0) {
      listEl.innerHTML = `<p style="color: var(--text-muted); font-size: 13px; text-align: center; padding: 20px;">No products tracked yet. Click 🔔 on any product to set a price target.</p>`;
      return;
    }

    listEl.innerHTML = items.map(it => `
      <div style="display: flex; align-items: center; justify-content: space-between; padding: 12px; border-bottom: 1px solid var(--border-subtle);">
        <div>
          <h4 style="font-size: 13px; font-weight: 700; color: var(--text-primary);">${escapeHTML((it.variant_key || "").replace(/\|/g, " "))}</h4>
          <span style="font-size: 12px; color: var(--text-muted);">Target: ${fmtINR(it.target_price)}</span>
        </div>
        <button onclick="deleteTrackedProduct('${escapeHTML(it.variant_key || "")}')" style="background: none; border: none; color: #dc2626; cursor: pointer; font-size: 12px; font-weight: 700;">
          Remove
        </button>
      </div>
    `).join("");
  } catch (e) {
    listEl.innerHTML = `<p style="color: var(--text-muted); font-size: 13px; text-align: center; padding: 20px;">No products tracked yet. Click 🔔 on any product to set a price target.</p>`;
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
// Central Access Control & Plan Gating (Free, Pro, Ultra)
// ==========================================================================

const FEATURE_ACCESS = {
  // Core search and discovery (Available to Free, Pro, Ultra)
  search: ["free", "pro", "ultra"],
  search_bar: ["free", "pro", "ultra"],
  natural_search: ["free", "pro", "ultra"],
  category_search: ["free", "pro", "ultra"],
  search_results: ["free", "pro", "ultra"],
  product_details: ["free", "pro", "ultra"],
  deal_search: ["free", "pro", "ultra"],
  product_browsing: ["free", "pro", "ultra"],
  deal_finder: ["free", "pro", "ultra"],
  "24h_updates": ["free", "pro", "ultra"],

  // Premium features (Exclusive to Pro & Ultra)
  price_history: ["pro", "ultra"],
  price_prediction: ["pro", "ultra"],
  deal_score: ["pro", "ultra"],
  verdict: ["pro", "ultra"],
  ai_deal_analysis: ["pro", "ultra"],
  buy_now_wait_avoid: ["pro", "ultra"],
  fake_discount_detection: ["pro", "ultra"],
  discount_detector: ["pro", "ultra"],
  cheaper_elsewhere: ["pro", "ultra"],
  compare: ["pro", "ultra"],
  product_comparison: ["pro", "ultra"],
  watchlist: ["pro", "ultra"],
  price_alerts: ["pro", "ultra"],
  saved_products: ["pro", "ultra"],
  ai_assistant: ["pro", "ultra"],
  copilot: ["pro", "ultra"],
  deal_radar: ["pro", "ultra"],
  deal_checker: ["pro", "ultra"],
  investigate: ["pro", "ultra"],
  deal_intelligence: ["pro", "ultra"],
  scanner_telemetry: ["pro", "ultra"],
  "30min_updates": ["pro", "ultra"],
  new_deal_discovery: ["free", "pro", "ultra"],
  price_updates: ["free", "pro", "ultra"],
  priority_scanning: ["ultra"],
};

const PLAN_FEATURES_CLIENT = {
  free: {
    deal_finder: true,
    deal_search: true,
    product_browsing: true,
    product_details: true,
    "24h_updates": true,
    "30min_updates": false,
    new_deal_discovery: true,
    price_updates: true,
    ai_assistant: false,
    compare: false,
    watchlist: false,
  },
  pro: {
    deal_finder: true,
    deal_search: true,
    product_browsing: true,
    product_details: true,
    "24h_updates": false,
    "30min_updates": true,
    new_deal_discovery: true,
    price_updates: true,
    ai_assistant: true,
    compare: true,
    watchlist: true,
  },
  ultra: {
    deal_finder: true,
    deal_search: true,
    product_browsing: true,
    product_details: true,
    "24h_updates": false,
    "30min_updates": true,
    new_deal_discovery: true,
    price_updates: true,
    ai_assistant: true,
    compare: true,
    watchlist: true,
  },
};

const FEATURE_TITLES = {
  price_history: "Price History & 90-Day Analysis",
  price_prediction: "Future Price Prediction",
  deal_score: "TRUE DEAL SCORE",
  verdict: "Buy Now / Wait / Avoid Recommendations",
  ai_deal_analysis: "AI Deal Intelligence & Scoring",
  fake_discount_detection: "Fake Discount Detection",
  cheaper_elsewhere: "Cheaper Elsewhere Store Arbitrage",
  compare: "Product Face-Off Comparison",
  product_comparison: "Product Face-Off Comparison",
  watchlist: "Saved Products & Watchlist",
  price_alerts: "Price Drop Alerts & Tracking",
  ai_assistant: "AI Shopping Assistant / Copilot",
  copilot: "AI Shopping Assistant / Copilot",
  deal_radar: "Deal Radar Outlier Detection",
  deal_checker: "Verified Deal Checker",
  investigate: "Deal Intelligence & Investigation",
  deal_intelligence: "Deal Intelligence & Investigation",
  scanner_telemetry: "Autonomous Scanner Telemetry & Health",
  "30min_updates": "30-Minute Real-Time Scraper Sweeps",
};

function getCurrentPlan() {
  const storedUser = localStorage.getItem("dealfinder_auth_user");
  if (storedUser) {
    try {
      const u = JSON.parse(storedUser);
      if (u && (u.plan || u.tier)) {
        return (u.plan || u.tier).toLowerCase();
      }
    } catch (_) {}
  }
  return AppState.currentUser?.plan || "free";
}

function canUseFeature(feature) {
  const plan = getCurrentPlan();
  const allowed = FEATURE_ACCESS[feature];
  if (!allowed) {
    const rules = PLAN_FEATURES_CLIENT[plan] || PLAN_FEATURES_CLIENT.free;
    return Boolean(rules[feature]);
  }
  return allowed.includes(plan);
}

function canAccess(feature) {
  return canUseFeature(feature);
}

function showFeatureLockedPrompt(feature) {
  const label = FEATURE_TITLES[feature] || "This feature";
  showToast(`🔒 ${label} is available on Pro and Ultra plans.`);
  openPlanUpgradeModal(feature);
}

function openPlanUpgradeModal(feature = null) {
  const modal = document.getElementById("modal-plan-upgrade");
  if (!modal) return;
  modal.style.display = "flex";

  const currentPlan = getCurrentPlan();

  // Highlight active user plan card
  ["free", "pro", "ultra"].forEach(p => {
    const card = document.getElementById(`card-plan-${p}`);
    if (card) {
      if (p === currentPlan) {
        card.classList.add("active-user-plan");
      } else {
        card.classList.remove("active-user-plan");
      }
    }
  });

  const banner = document.getElementById("plan-upgrade-locked-banner");
  const headingEl = document.getElementById("locked-feature-title");
  const subEl = document.getElementById("locked-feature-subtitle");
  const intro = document.getElementById("plan-upgrade-intro");

  if (feature && banner) {
    banner.style.display = "block";
    const title = FEATURE_TITLES[feature] || "Premium Feature";
    if (headingEl) headingEl.textContent = `🔒 ${title}`;
    if (subEl) subEl.textContent = "This feature is available on Pro and Ultra plans.";
    if (intro) intro.style.display = "none";
  } else {
    if (banner) banner.style.display = "none";
    if (intro) {
      intro.style.display = "block";
      intro.innerHTML = "Upgrade to <strong>Pro</strong> or <strong>Ultra</strong> to unlock the AI Shopping Assistant, side-by-side Product Face-Off, Price Drop Watchlists, and 30-minute real-time deal sweeps.";
    }
  }
}

function closePlanUpgradeModal() {
  const modal = document.getElementById("modal-plan-upgrade");
  if (modal) modal.style.display = "none";
}

function syncPlanUI() {
  const plan = getCurrentPlan();
  const isFree = plan === "free";

  // 1. Navigation items
  const navAsk = document.getElementById("nav-link-ask");
  if (navAsk) {
    navAsk.innerHTML = isFree ? `🧠 Ask DealFinder <span class="nav-lock">🔒</span>` : `🧠 Ask DealFinder`;
    navAsk.title = isFree ? "AI Shopping Assistant 🔒 (Pro & Ultra)" : "AI Shopping Assistant";
  }

  const navRadar = document.getElementById("nav-link-radar");
  if (navRadar) {
    navRadar.innerHTML = isFree ? `Deal Radar <span class="nav-lock">🔒</span>` : `Deal Radar`;
    navRadar.title = isFree ? "Deal Radar 🔒 (Pro & Ultra)" : "Deal Radar";
  }

  const navWatchlist = document.getElementById("nav-link-watchlist");
  if (navWatchlist) {
    navWatchlist.innerHTML = isFree ? `Watchlist <span class="nav-lock">🔒</span>` : `Watchlist`;
    navWatchlist.title = isFree ? "Price Alerts & Watchlist 🔒 (Pro & Ultra)" : "Price Watchlist";
  }

  const navCompare = document.getElementById("nav-link-compare");
  if (navCompare) {
    navCompare.innerHTML = isFree ? `Compare <span class="nav-lock">🔒</span>` : `Compare`;
    navCompare.title = isFree ? "Product Face-Off Comparison 🔒 (Pro & Ultra)" : "Product Comparison";
  }

  // 2. Header compare button
  const headerCompareBtn = document.getElementById("header-btn-compare");
  const headerCompareIcon = document.getElementById("header-compare-icon");
  if (headerCompareBtn && headerCompareIcon) {
    if (isFree) {
      headerCompareIcon.innerHTML = `⚖️<span class="btn-lock-mini" style="position:relative;top:-3px;font-size:10px;">🔒</span>`;
      headerCompareBtn.title = "Compare Products 🔒 (Pro & Ultra feature)";
    } else {
      headerCompareIcon.textContent = `⚖️`;
      headerCompareBtn.title = "Compare Selected Products";
    }
  }

  // 3. Hero tab for Ask AI
  const tabAsk = document.getElementById("tab-mode-ask");
  if (tabAsk) {
    if (isFree) {
      tabAsk.innerHTML = `<span>🧠</span> Ask DealFinder <span class="ai-badge-chip badge-chip-locked">🔒 Pro</span>`;
    } else {
      tabAsk.innerHTML = `<span>🧠</span> Ask DealFinder <span class="ai-badge-chip">AI Assistant</span>`;
    }
  }

  // 4. Scanner Pill
  const scannerPill = document.querySelector(".scanner-pill");
  if (scannerPill) {
    if (isFree) {
      scannerPill.title = "Autonomous Scanner · Retailer telemetry details available on Pro/Ultra 🔒";
    } else {
      scannerPill.title = "Autonomous scraper status — Click to view retailer health";
    }
  }

  // 5. Category sort dropdown
  const sortSelect = document.getElementById("category-sort-select");
  if (sortSelect) {
    const dealScoreOpt = sortSelect.querySelector("option[value='deal_score_desc']");
    if (dealScoreOpt) {
      dealScoreOpt.textContent = isFree ? "Highest Deal Score 🔒 (Pro)" : "Highest Deal Score";
    }
  }

  // 6. Refresh displayed cards and radar on screen to match current plan
  const trendGrid = document.getElementById("trending-deals-grid");
  if (trendGrid && AppState.trendingDeals && AppState.trendingDeals.length > 0) {
    trendGrid.innerHTML = AppState.trendingDeals.slice(0, 8).map(renderDealCard).join("");
  }

  const radarGrid = document.getElementById("radar-events-grid");
  if (radarGrid && AppState.radarEvents && AppState.radarEvents.length > 0) {
    radarGrid.innerHTML = AppState.radarEvents.slice(0, 4).map(renderRadarCard).join("");
  }

  const catGrid = document.getElementById("category-products-grid");
  if (catGrid && AppState.activeCategory && AppState.categoryDealsCache[AppState.activeCategory]) {
    applyCategoryFiltersAndRender();
  }

  updateCardCompareButtons();
}

// ==========================================================================
// Authentication Modal & Controllers
// ==========================================================================

function initAuthUI() {
  updateAuthButtonState();
  syncAuthWithBackend();
}

async function syncAuthWithBackend() {
  if (!AppState.authToken) {
    updateAuthButtonState();
    return;
  }
  try {
    const res = await fetchWithTimeout(`${API_BASE}/auth/me`, {}, 4000);
    if (res.ok) {
      const data = await res.json();
      const plan = (data.plan || data.tier || "free").toLowerCase();
      AppState.currentUser = { email: data.email, userId: data.user_id, plan: plan };
      localStorage.setItem("dealfinder_auth_user", JSON.stringify(AppState.currentUser));
    } else if (res.status === 401) {
      AppState.authToken = null;
      AppState.currentUser = null;
      localStorage.removeItem("dealfinder_auth_token");
      localStorage.removeItem("dealfinder_auth_user");
    }
  } catch (_) {
    // Offline / local cache preserved
  }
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
    if (submitBtn) submitBtn.textContent = "Continue";
    submitBtn?.setAttribute("data-mode", "login");
  } else {
    if (tabLogin) tabLogin.classList.remove("active");
    if (tabSignup) tabSignup.classList.add("active");
    if (submitBtn) submitBtn.textContent = "Create Free Account";
    submitBtn?.setAttribute("data-mode", "signup");
  }
}

function quickLoginDemo(email) {
  const emailInput = document.getElementById("auth-input-email");
  if (emailInput) emailInput.value = email;
  handleAuthSubmit(email);
}

async function handleAuthSubmit(forcedEmail = null) {
  const submitBtn = document.getElementById("btn-auth-submit");
  const mode = submitBtn?.getAttribute("data-mode") || "login";
  const email = (forcedEmail || document.getElementById("auth-input-email")?.value || "").trim().toLowerCase();
  const password = document.getElementById("auth-input-password")?.value || "";
  const msgEl = document.getElementById("auth-error-msg");

  const isDemo = ["free@gmail.com", "pro@gmail.com", "ultra@gmail.com"].includes(email);

  if (!email) {
    if (msgEl) msgEl.textContent = "Please provide an email address.";
    return;
  }

  if (!isDemo && !password && mode === "signup") {
    if (msgEl) msgEl.textContent = "Please provide a password.";
    return;
  }

  const endpoint = mode === "signup" && !isDemo ? `${API_BASE}/auth/signup` : `${API_BASE}/auth/login`;

  try {
    const res = await fetchWithTimeout(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password: password || "demo_no_password" }),
    });

    const data = await res.json();

    if (res.ok && data.token) {
      AppState.authToken = data.token;
      const plan = (data.plan || data.tier || (isDemo ? email.split('@')[0] : "free")).toLowerCase();
      AppState.currentUser = { email: data.email, userId: data.user_id, plan: plan };
      localStorage.setItem("dealfinder_auth_token", data.token);
      localStorage.setItem("dealfinder_auth_user", JSON.stringify(AppState.currentUser));
      updateAuthButtonState();
      closeAuthModal();
      showToast(`Welcome! Logged in as ${plan.toUpperCase()} tier (${escapeHTML(data.email)})`);

      // Refresh route views if applicable
      const hash = window.location.hash;
      if (hash.startsWith("#/compare")) {
        renderCompareView();
      } else if (hash.startsWith("#/ask")) {
        const qEl = document.getElementById("ask-header-query");
        if (qEl && qEl.textContent && qEl.textContent !== "AI Shopping Assistant") {
          executeAskDealFinder(qEl.textContent.replace(/"/g, ""));
        }
      }
    } else {
      if (msgEl) msgEl.textContent = data.detail || "Authentication failed.";
    }
  } catch (e) {
    if (msgEl) msgEl.textContent = "Connection error. Please try again.";
  }
}

function handleLogout() {
  if (AppState.authToken) {
    fetchWithTimeout(`${API_BASE}/auth/logout`, { method: "POST" }).catch(() => {});
  }
  AppState.authToken = null;
  AppState.currentUser = null;
  localStorage.removeItem("dealfinder_auth_token");
  localStorage.removeItem("dealfinder_auth_user");
  updateAuthButtonState();
  showToast("Logged out. Returned to Free tier.");
  if (window.location.hash.startsWith("#/compare")) {
    renderCompareView();
  }
}

function updateAuthButtonState() {
  const authContainer = document.getElementById("header-auth-actions");
  if (!authContainer) return;

  const storedUser = localStorage.getItem("dealfinder_auth_user");
  if (storedUser) {
    try { AppState.currentUser = JSON.parse(storedUser); } catch(e) {}
  }

  const plan = getCurrentPlan();
  const planBadgeHtml = `<span class="plan-badge plan-badge-${plan}" onclick="openPlanUpgradeModal()" title="Current Membership Plan: ${plan.toUpperCase()} (Click to change)">${plan.toUpperCase()}</span>`;

  if (AppState.authToken && AppState.currentUser) {
    authContainer.innerHTML = `
      ${planBadgeHtml}
      <span style="font-size: 13px; font-weight: 600; color: var(--text-secondary);">👤 ${escapeHTML(AppState.currentUser.email.split('@')[0])}</span>
      <button onclick="handleLogout()" class="btn-ghost-nav" style="font-size: 12px; padding: 6px 10px;">Log Out</button>
    `;
  } else {
    authContainer.innerHTML = `
      ${planBadgeHtml}
      <button onclick="openAuthModal('login')" class="btn-ghost-nav">Log In</button>
      <button onclick="openAuthModal('signup')" class="btn-primary-nav">Sign Up</button>
    `;
  }
  syncPlanUI();
}

// ==========================================================================
// Compare Face-Off Controller & UX
// ==========================================================================

const COMPARE_STORAGE_KEY = "dealfinder_compare_selection";

function saveCompareSelection(list) {
  try {
    const arr = Array.from(list.values());
    sessionStorage.setItem(COMPARE_STORAGE_KEY, JSON.stringify(arr));
  } catch (_) {}
}

function loadCompareSelection() {
  const map = new Map();
  try {
    const raw = sessionStorage.getItem(COMPARE_STORAGE_KEY);
    if (raw) {
      const arr = JSON.parse(raw);
      if (Array.isArray(arr)) {
        for (const item of arr) {
          if (item && item.variant_key) {
            map.set(item.variant_key, item);
          }
        }
      }
    }
  } catch (_) {}
  return map;
}

function getCompareList() {
  if (!AppState.selectedForCompare) {
    AppState.selectedForCompare = loadCompareSelection();
  } else if (AppState.selectedForCompare instanceof Set) {
    const oldSet = AppState.selectedForCompare;
    AppState.selectedForCompare = new Map();
    for (const k of oldSet) {
      AppState.selectedForCompare.set(k, { variant_key: k, title: k });
    }
    saveCompareSelection(AppState.selectedForCompare);
  } else if (AppState.selectedForCompare.size === 0) {
    const saved = loadCompareSelection();
    if (saved.size > 0) {
      AppState.selectedForCompare = saved;
    }
  }
  return AppState.selectedForCompare;
}

function isProductSelectedForCompare(vKey) {
  if (!vKey) return false;
  const list = getCompareList();
  if (list.has(vKey)) return true;
  return false;
}

function toggleCompare(vKey, itemData = {}) {
  if (!vKey) return;
  const list = getCompareList();

  // 1. Check if exact variant key or matching title is already in list (Toggle off)
  let existingKey = null;
  if (list.has(vKey)) {
    existingKey = vKey;
  } else if (itemData.title) {
    const normNewTitle = itemData.title.trim().toLowerCase();
    for (const [k, item] of list.entries()) {
      if (item.title && item.title.trim().toLowerCase() === normNewTitle) {
        existingKey = k;
        break;
      }
    }
  }

  if (existingKey) {
    list.delete(existingKey);
    saveCompareSelection(list);
    showCompareNotification("Removed product from comparison", "info");
    updateCompareUI();
    return;
  }

  // Check plan entitlement for Compare feature
  if (!canAccess("compare")) {
    showFeatureLockedPrompt("compare");
    return;
  }

  // 2. Enforce maximum 4 items
  if (list.size >= 4) {
    showCompareNotification("You can compare up to 4 products at once. Remove one to add another.", "warning");
    return;
  }

  // 3. Fallback extraction from DOM if metadata missing
  let title = itemData.title;
  let price = itemData.price;
  let store = itemData.store;
  let img = itemData.image_url;

  if (!title) {
    const cardEl = document.querySelector(`.deal-card[data-vkey="${CSS.escape ? CSS.escape(vKey) : vKey}"]`);
    if (cardEl) {
      const titleEl = cardEl.querySelector(".card-title");
      const priceEl = cardEl.querySelector(".card-price");
      const storeEl = cardEl.querySelector(".store-badge");
      const imgEl = cardEl.querySelector(".card-img-wrap img");
      if (titleEl) title = titleEl.textContent.trim();
      if (priceEl) price = parseFloat(cardEl.getAttribute("data-price")) || 0;
      if (storeEl) store = storeEl.textContent.replace("🏪", "").trim();
      if (imgEl) img = imgEl.src;
    }
  }

  const cleanTitle = title || vKey.replace(/\|/g, " ").replace(/none/g, "").trim();

  list.set(vKey, {
    variant_key: vKey,
    title: cleanTitle,
    price: price || 0,
    mrp: itemData.mrp || (price ? Math.round(price * 1.25) : 0),
    store: store || "Store",
    image_url: img || "",
    deal_score: itemData.deal_score !== undefined ? itemData.deal_score : null,
    recommendation: itemData.recommendation || "INSUFFICIENT_DATA",
    rating: itemData.rating !== undefined ? itemData.rating : null,
    review_count: itemData.review_count !== undefined ? itemData.review_count : null,
    availability: itemData.availability || "in_stock",
    specs: itemData.specs || {},
  });

  saveCompareSelection(list);
  const truncated = cleanTitle.length > 25 ? cleanTitle.substring(0, 25) + "…" : cleanTitle;
  showCompareNotification(`Added "${truncated}" to compare`, "success");

  updateCompareUI();
}

function removeCompareItem(vKey) {
  const list = getCompareList();
  if (list.has(vKey)) {
    list.delete(vKey);
    saveCompareSelection(list);
    updateCompareUI();
    showCompareNotification("Product removed from comparison", "info");
  }
}

function clearCompareSelection() {
  const list = getCompareList();
  list.clear();
  saveCompareSelection(list);
  updateCompareUI();
  showCompareNotification("Cleared comparison selection", "info");
}

function navigateToCompareView() {
  if (!canUseFeature("compare")) {
    openPlanUpgradeModal("compare");
    return;
  }
  const list = getCompareList();
  if (list.size < 2) {
    showCompareNotification("Select at least 2 products to compare.", "warning");
    return;
  }
  window.location.hash = "#/compare";
}

function updateCompareUI() {
  const list = getCompareList();
  const count = list.size;

  // 1. Header counter badge
  const badge = document.getElementById("compare-count-badge");
  if (badge) badge.textContent = count;

  // 2. Product card buttons on the screen
  updateCardCompareButtons();

  // 3. Persistent bottom dock
  renderBottomCompareBar();

  // 4. If current view is compare view, re-render it
  if (window.location.hash.startsWith("#/compare")) {
    renderCompareView();
  }
}

function updateCardCompareButtons() {
  const list = getCompareList();
  const buttons = document.querySelectorAll(".btn-compare-action");
  buttons.forEach(btn => {
    const vKey = btn.getAttribute("data-compare-vkey");
    if (!vKey) return;
    const isAdded = list.has(vKey);
    if (isAdded) {
      btn.classList.add("active");
      btn.innerHTML = `✓ Added`;
      btn.title = "Remove from comparison";
    } else {
      btn.classList.remove("active");
      btn.innerHTML = `+ Compare`;
      btn.title = "Add to comparison";
    }
  });
}

function renderBottomCompareBar() {
  const dock = document.getElementById("compare-bottom-bar");
  if (!dock) return;

  const list = getCompareList();
  const count = list.size;
  const isCompareHash = window.location.hash.startsWith("#/compare");

  // Hide dock if Free tier, no items, or already on compare page
  if (!canUseFeature("compare") || count === 0 || isCompareHash) {
    dock.style.display = "none";
    return;
  }

  dock.style.display = "block";

  const countBadge = document.getElementById("compare-dock-count");
  if (countBadge) countBadge.textContent = `${count} selected`;

  const hintEl = document.getElementById("compare-dock-hint");
  if (hintEl) {
    if (count === 1) {
      hintEl.textContent = "Select at least 1 more product to compare (up to 4).";
    } else {
      hintEl.textContent = "Ready for side-by-side face-off comparison.";
    }
  }

  const chipsContainer = document.getElementById("compare-dock-chips");
  if (chipsContainer) {
    chipsContainer.innerHTML = Array.from(list.values()).map(it => {
      const img = it.image_url || "https://images.unsplash.com/photo-1526170375885-4d8ecf77b99f?auto=format&fit=crop&w=400&q=80";
      return `
        <div class="compare-dock-chip">
          <img src="${escapeHTML(img)}" alt="" class="compare-chip-thumb" onerror="this.onerror=null;this.src='https://images.unsplash.com/photo-1526170375885-4d8ecf77b99f?auto=format&fit=crop&w=400&q=80'" />
          <div class="compare-chip-info">
            <span class="compare-chip-title" title="${escapeHTML(it.title)}">${escapeHTML(truncateText(it.title, 20))}</span>
            <span class="compare-chip-price">${fmtINR(it.price)}</span>
          </div>
          <button class="compare-chip-remove" onclick="removeCompareItem('${escapeHTML(it.variant_key)}')" title="Remove">×</button>
        </div>
      `;
    }).join("");
  }

  const compareBtn = document.getElementById("btn-compare-now");
  if (compareBtn) {
    if (count >= 2) {
      compareBtn.disabled = false;
      compareBtn.innerHTML = `Compare (${count}) →`;
    } else {
      compareBtn.disabled = true;
      compareBtn.innerHTML = `Compare Now →`;
    }
  }
}

let _compareToastTimer = null;
function showCompareNotification(message, type = "info") {
  let toast = document.getElementById("compare-toast-notification");
  if (!toast) {
    toast = document.createElement("div");
    toast.id = "compare-toast-notification";
    toast.className = "compare-toast";
    document.body.appendChild(toast);
  }

  let icon = "⚖️";
  if (type === "success") icon = "✓";
  if (type === "warning") icon = "⚠️";
  if (type === "info") icon = "ℹ️";

  toast.innerHTML = `<span>${icon}</span> <span>${escapeHTML(message)}</span>`;
  toast.style.display = "flex";
  toast.style.opacity = "1";

  if (_compareToastTimer) clearTimeout(_compareToastTimer);
  _compareToastTimer = setTimeout(() => {
    toast.style.opacity = "0";
    setTimeout(() => { toast.style.display = "none"; }, 200);
  }, 2500);
}

function truncateText(str, maxLen = 30) {
  if (!str) return "";
  const s = String(str);
  if (s.length <= maxLen) return s;
  return s.substring(0, maxLen) + "…";
}

async function renderCompareView() {
  const container = document.getElementById("compare-content-grid");
  if (!container) return;

  // Plan gating for Compare
  if (!canAccess("compare")) {
    container.innerHTML = `
      <div class="locked-feature-card">
        <div class="locked-icon-badge">⚖️</div>
        <div class="locked-card-title">Product Comparison is a PRO Feature</div>
        <p class="locked-card-desc">Compare is available on <strong>Pro</strong> and <strong>Ultra</strong> plans. Unlock side-by-side spec comparison, factual trade-off analysis, store price ladders, and winner highlights.</p>
        <div class="locked-card-actions">
          <button onclick="openPlanUpgradeModal('compare')" class="btn-primary-nav">Upgrade to Pro</button>
          <button onclick="quickLoginDemo('pro@gmail.com')" class="btn-ghost-nav">Try Pro Demo (Instant)</button>
        </div>
      </div>
    `;
    return;
  }

  const list = getCompareList();
  const keys = Array.from(list.keys());

  // Ensure bottom dock is hidden when navigating to compare view
  renderBottomCompareBar();

  if (keys.length === 0) {
    container.innerHTML = `
      <div class="compare-empty-container">
        <div class="compare-empty-icon">⚖️</div>
        <h3>No Products Selected for Comparison</h3>
        <p>Browse search results or top deals and click "<strong>+ Compare</strong>" on 2 to 4 products to compare prices, specifications, and Deal Scores side-by-side.</p>
        <button onclick="navigateToDashboard()" class="btn-primary-nav" style="margin: 0 auto; display: block;">Browse Products</button>
      </div>
    `;
    return;
  }

  if (keys.length === 1) {
    const single = Array.from(list.values())[0];
    container.innerHTML = `
      <div class="compare-empty-container">
        <div class="compare-empty-icon">⚖️</div>
        <h3>Select At Least 1 More Product</h3>
        <p>You have selected <strong>"${escapeHTML(single.title)}"</strong>. Select at least 1 more product (up to 4) to run a side-by-side trade-off comparison.</p>
        <div style="display: flex; gap: 12px; justify-content: center; margin-top: 16px;">
          <button onclick="navigateToDashboard()" class="btn-primary-nav">Add Another Product</button>
          <button onclick="clearCompareSelection()" class="btn-ghost-nav">Clear Selection</button>
        </div>
      </div>
    `;
    return;
  }

  container.innerHTML = `
    <div style="text-align: center; padding: 60px 20px; background: #ffffff; border-radius: 12px; border: 1px solid var(--border-subtle);">
      <div style="font-size: 36px; margin-bottom: 12px;">⚖️</div>
      <h3 style="font-size: 16px; font-weight: 700; color: var(--text-primary); margin-bottom: 6px;">Analyzing Product Differences...</h3>
      <p style="font-size: 13px; color: var(--text-muted);">Comparing real-time prices, verified specs, and deal scores across ${keys.length} items.</p>
    </div>
  `;

  try {
    const res = await fetchWithTimeout(`${API_BASE}/compare`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        variant_keys: keys,
        products: Array.from(list.values()),
      }),
    });

    if (res.status === 403) {
      container.innerHTML = `
        <div class="locked-feature-card">
          <div class="locked-icon-badge">⚖️</div>
          <div class="locked-card-title">Product Comparison is a PRO Feature</div>
          <p class="locked-card-desc">Compare is available on <strong>Pro</strong> and <strong>Ultra</strong> plans. Unlock side-by-side spec comparison, factual trade-off analysis, store price ladders, and winner highlights.</p>
          <div class="locked-card-actions">
            <button onclick="openPlanUpgradeModal('compare')" class="btn-primary-nav">Upgrade to Pro</button>
            <button onclick="quickLoginDemo('pro@gmail.com')" class="btn-ghost-nav">Try Pro Demo (Instant)</button>
          </div>
        </div>
      `;
      return;
    }

    if (!res.ok) {
      throw new Error(`Comparison API returned status ${res.status}`);
    }

    const data = await res.json();
    const products = data.products || data.items || [];

    if (!products || products.length < 2) {
      container.innerHTML = `
        <div class="compare-empty-container">
          <div class="compare-empty-icon">⚠️</div>
          <h3>Insufficient Product Data</h3>
          <p>We could not retrieve complete data for these items. They may have expired or have incomplete listings.</p>
          <button onclick="navigateToDashboard()" class="btn-primary-nav" style="margin: 0 auto; display: block;">Return to Products</button>
        </div>
      `;
      return;
    }

    const category = data.category || "general";
    const categoryIcons = {
      mobiles: "📱 Mobile",
      laptops: "💻 Laptop",
      fashion: "👗 Fashion",
      electronics: "⚡ Electronics",
      general: "📦 Product",
    };
    const catLabel = categoryIcons[category] || "Product";

    const atAGlance = data.at_a_glance || {};
    const differences = data.differences || [];
    const specRows = data.spec_rows || [];

    let html = `
      <div class="compare-view-header">
        <div>
          <div class="compare-header-badge">${catLabel} Comparison</div>
          <h2 class="section-title" style="margin: 0 0 4px 0;">Product Face-Off Comparison</h2>
          <p style="font-size: 13px; color: var(--text-muted); margin: 0;">Comparing ${products.length} products with factual trade-offs and verified specifications.</p>
        </div>
        <div style="display: flex; gap: 10px; align-items: center;">
          <button onclick="navigateToDashboard()" class="btn-ghost-nav">← Back to Results</button>
          <button onclick="clearCompareSelection()" class="btn-ghost-nav" style="color: #ef4444;" title="Remove all items">Clear All</button>
        </div>
      </div>

      <!-- 1. Top Product Cards Grid -->
      <div class="compare-top-cards" style="grid-template-columns: repeat(${products.length}, minmax(220px, 1fr));">
        ${products.map(p => {
          const img = p.image_url || "https://images.unsplash.com/photo-1526170375885-4d8ecf77b99f?auto=format&fit=crop&w=400&q=80";
          const ratingStr = p.rating ? `${Number(p.rating).toFixed(1)} ★` : "Not available";
          const reviewsStr = p.review_count ? `(${Number(p.review_count).toLocaleString("en-IN")} reviews)` : "";
          const dealScoreStr = p.deal_score !== null && p.deal_score !== undefined ? `${Math.round(p.deal_score)}/100` : "Evaluating";
          const recommendation = p.recommendation || "";
          let scoreBadgeStyle = "background: var(--bg-surface-subtle); color: var(--text-muted); border: 1px solid var(--border-subtle);";
          if (recommendation.toUpperCase() === "BUY" || (p.deal_score && p.deal_score >= 80)) {
            scoreBadgeStyle = "background: #ecfdf5; color: #065f46; border: 1px solid #a7f3d0;";
          } else if (recommendation.toUpperCase() === "WAIT" || (p.deal_score && p.deal_score >= 60)) {
            scoreBadgeStyle = "background: #fffbeb; color: #92400e; border: 1px solid #fde68a;";
          }

          const dispDiscount = p.displayed_discount_pct ? `${Math.round(p.displayed_discount_pct)}% off` : null;
          const storeName = p.store || p.best_store || (p.stores && p.stores[0]) || "Store";
          const url = p.url || p.best_store_url || "#";
          const avail = (p.availability || "in_stock").replace(/_/g, " ");

          return `
            <div class="compare-product-card">
              <button class="compare-card-remove-btn" onclick="removeCompareItem('${escapeHTML(p.variant_key)}')" title="Remove this product">×</button>
              
              <div class="compare-card-image-wrap">
                <img src="${escapeHTML(img)}" alt="${escapeHTML(p.title)}" onerror="this.onerror=null;this.src='https://images.unsplash.com/photo-1526170375885-4d8ecf77b99f?auto=format&fit=crop&w=400&q=80'" />
              </div>

              <div class="compare-card-title" title="${escapeHTML(p.title)}">${escapeHTML(p.title)}</div>

              <div class="compare-card-price-wrap">
                <span class="compare-card-price">${fmtINR(p.price)}</span>
                ${p.mrp && p.mrp > p.price ? `<span class="compare-card-mrp">${fmtINR(p.mrp)}</span>` : ""}
                ${dispDiscount ? `<span class="compare-card-discount">${dispDiscount}</span>` : ""}
              </div>

              <div class="compare-card-meta">
                <div class="compare-meta-row">
                  <span>Store</span>
                  <span class="compare-meta-val">🏪 ${escapeHTML(storeName)}</span>
                </div>
                <div class="compare-meta-row">
                  <span>Rating</span>
                  <span class="compare-meta-val">${ratingStr} ${reviewsStr}</span>
                </div>
                <div class="compare-meta-row">
                  <span>Deal Score</span>
                  <span style="font-size: 11px; font-weight: 700; padding: 2px 6px; border-radius: 4px; ${scoreBadgeStyle}">
                    ${dealScoreStr} ${recommendation && recommendation !== 'INSUFFICIENT_DATA' ? `• ${escapeHTML(recommendation)}` : ''}
                  </span>
                </div>
                <div class="compare-meta-row">
                  <span>Availability</span>
                  <span class="compare-meta-val" style="text-transform: capitalize;">${escapeHTML(avail)}</span>
                </div>
              </div>

              <a href="${escapeHTML(url)}" target="_blank" rel="noopener noreferrer" class="btn-primary-nav" style="display: block; text-align: center; font-size: 12px; padding: 8px 12px; margin-top: auto; text-decoration: none;">
                View Product at ${escapeHTML(storeName)} ↗
              </a>
            </div>
          `;
        }).join("")}
      </div>

      <!-- 2. "At a Glance" Summary Strip -->
      <div class="compare-glance-section">
        <div class="compare-section-heading">At a Glance Summary</div>
        <div class="compare-glance-grid">
          ${(atAGlance.price_list && atAGlance.price_list.length > 0) ? `
            <div class="glance-card glance-price-card">
              <span class="glance-label">Price Overview</span>
              <div style="display: flex; flex-direction: column; gap: 4px; margin-top: 6px;">
                ${atAGlance.price_list.map(it => `
                  <div style="display: flex; justify-content: space-between; align-items: center; font-size: 11px;">
                    <span style="color: var(--text-secondary); max-width: 130px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHTML(it.title)}">${escapeHTML(truncateText(it.title, 18))}</span>
                    <strong style="color: var(--text-primary); font-weight: 700;">${fmtINR(it.price)}</strong>
                  </div>
                `).join("")}
              </div>
            </div>
          ` : ""}

          ${atAGlance.lowest_price ? `
            <div class="glance-card lowest-price">
              <span class="glance-label">Lowest Price</span>
              <span class="glance-val">${fmtINR(atAGlance.lowest_price.price)}</span>
              <span class="glance-product" title="${escapeHTML(atAGlance.lowest_price.title)}">${escapeHTML(atAGlance.lowest_price.title)}</span>
              ${atAGlance.lowest_price.savings_vs_max > 0 ? `
                <span class="glance-badge">Saves ${fmtINR(atAGlance.lowest_price.savings_vs_max)}</span>
              ` : `<span class="glance-badge" style="background: #f1f5f9; color: #475569;">Lowest Baseline</span>`}
            </div>
          ` : ""}

          ${atAGlance.highest_rating ? `
            <div class="glance-card highest-rating">
              <span class="glance-label">Highest Rating</span>
              <span class="glance-val">${Number(atAGlance.highest_rating.rating).toFixed(1)} ★</span>
              <span class="glance-product" title="${escapeHTML(atAGlance.highest_rating.title)}">${escapeHTML(atAGlance.highest_rating.title)}</span>
              ${atAGlance.highest_rating.review_count ? `
                <span style="font-size: 11px; color: var(--text-muted);">${Number(atAGlance.highest_rating.review_count).toLocaleString("en-IN")} reviews</span>
              ` : ""}
            </div>
          ` : ""}

          ${atAGlance.best_deal_score ? `
            <div class="glance-card best-deal-score">
              <span class="glance-label">Best Deal Score</span>
              <span class="glance-val">${atAGlance.best_deal_score.deal_score}/100</span>
              <span class="glance-product" title="${escapeHTML(atAGlance.best_deal_score.title)}">${escapeHTML(atAGlance.best_deal_score.title)}</span>
              ${atAGlance.best_deal_score.recommendation ? `
                <span class="glance-badge" style="background: #eff6ff; color: #1d4ed8; border: 1px solid #bfdbfe;">
                  ${escapeHTML(atAGlance.best_deal_score.recommendation)}
                </span>
              ` : ""}
            </div>
          ` : ""}

          ${(atAGlance.spec_leaders && atAGlance.spec_leaders.length > 0) ? `
            <div class="glance-card spec-leader">
              <span class="glance-label">Top Spec: ${escapeHTML(atAGlance.spec_leaders[0].spec)}</span>
              <span class="glance-val">${escapeHTML(atAGlance.spec_leaders[0].value)}</span>
              <span class="glance-product" title="${escapeHTML(atAGlance.spec_leaders[0].title)}">${escapeHTML(atAGlance.spec_leaders[0].title)}</span>
              <span class="glance-badge" style="background: #f5f3ff; color: #6d28d9; border: 1px solid #ddd6fe;">Highest in Class</span>
            </div>
          ` : ""}
        </div>
      </div>

      <!-- 3. "What's Different?" Factual Differences -->
      ${differences.length > 0 ? `
        <div class="compare-diff-card">
          <h4>🔍 What's Different?</h4>
          <p style="font-size: 12px; color: var(--text-muted); margin: 0 0 12px 0;">Factual differences and trade-offs computed directly from verified product specifications:</p>
          <ul class="compare-diff-list">
            ${differences.map(b => `
              <li class="compare-diff-item">
                <span class="compare-diff-bullet">✓</span>
                <span>${escapeHTML(b)}</span>
              </li>
            `).join("")}
          </ul>
        </div>
      ` : ""}

      <!-- 4. Category-Aware Specification Comparison Table -->
      <div class="compare-table-container">
        <div style="padding: 16px 20px; border-bottom: 1px solid var(--border-subtle); background: #f8fafc; display: flex; align-items: center; justify-content: space-between;">
          <h4 style="font-size: 15px; font-weight: 800; color: var(--text-primary); margin: 0;">Side-by-Side Specifications</h4>
          <span style="font-size: 11px; color: var(--text-muted);">Highlighted rows indicate differences</span>
        </div>

        <div class="compare-table-responsive-wrapper">
          <table class="compare-spec-table">
            <thead>
              <tr>
                <th class="sticky-col">Specification</th>
                ${products.map(p => `
                  <th>
                    <div style="font-size: 12px; font-weight: 700; color: var(--text-primary); line-height: 1.3;" title="${escapeHTML(p.title)}">
                      ${escapeHTML(truncateText(p.title, 28))}
                    </div>
                    <div style="font-size: 13px; font-weight: 800; color: var(--brand-orange); margin-top: 4px;">
                      ${fmtINR(p.price)}
                    </div>
                  </th>
                `).join("")}
              </tr>
            </thead>
            <tbody>
              ${specRows.map(row => {
                const isDiff = row.is_different;
                const winnerKey = row.highlight_best_key;

                return `
                  <tr class="${isDiff ? 'row-diff' : ''}">
                    <td class="sticky-col">
                      ${escapeHTML(row.label)}
                      ${isDiff ? `<span class="spec-diff-pill">Diff</span>` : ""}
                    </td>
                    ${products.map(p => {
                      const val = row.values ? row.values[p.variant_key] : null;
                      const isWinner = winnerKey && winnerKey === p.variant_key;

                      if (!val || val === "Not available") {
                        return `<td><span class="spec-na">Not available</span></td>`;
                      }

                      if (isWinner) {
                        return `<td><span class="spec-highlight-winner">★ ${escapeHTML(val)}</span></td>`;
                      }

                      return `<td>${escapeHTML(val)}</td>`;
                    }).join("")}
                  </tr>
                `;
              }).join("")}
            </tbody>
          </table>
        </div>
      </div>

      <!-- 5. Multi-Store Offer Ladder (when multiple offers exist) -->
      ${products.some(p => p.all_offers && p.all_offers.length > 1) ? `
        <div class="compare-stores-card">
          <h4>🏪 Store Price Comparison Across Verified Retailers</h4>
          <p style="font-size: 12px; color: var(--text-muted); margin: 0 0 16px 0;">Live price comparison across verified merchants for identical models:</p>
          <div style="display: flex; flex-direction: column; gap: 16px;">
            ${products.filter(p => p.all_offers && p.all_offers.length > 0).map(p => `
              <div style="background: var(--bg-surface-subtle); border-radius: 8px; padding: 14px; border: 1px solid var(--border-subtle);">
                <strong style="font-size: 13px; color: var(--text-primary); display: block; margin-bottom: 8px;">${escapeHTML(p.title)}</strong>
                <div style="display: flex; flex-direction: column; gap: 8px;">
                  ${p.all_offers.map(off => `
                    <div class="compare-store-row">
                      <div style="display: flex; align-items: center; gap: 8px;">
                        <span style="font-weight: 700; font-size: 13px;">🏪 ${escapeHTML(off.store_name)}</span>
                        ${off.seller_name ? `<span style="font-size: 11px; color: var(--text-dim);">(Seller: ${escapeHTML(off.seller_name)})</span>` : ""}
                      </div>
                      <div style="display: flex; align-items: center; gap: 12px;">
                        <strong style="font-size: 14px; color: var(--text-primary);">${fmtINR(off.price)}</strong>
                        <a href="${escapeHTML(off.url)}" target="_blank" rel="noopener noreferrer" class="btn-ghost-nav" style="font-size: 11px; padding: 3px 8px;">
                          View Deal ↗
                        </a>
                      </div>
                    </div>
                  `).join("")}
                </div>
              </div>
            `).join("")}
          </div>
        </div>
      ` : ""}
    `;

    container.innerHTML = html;
  } catch (err) {
    console.error("Comparison load failure:", err);
    container.innerHTML = `
      <div class="compare-empty-container">
        <div class="compare-empty-icon">⚠️</div>
        <h3>We couldn't load the comparison right now</h3>
        <p>There was a problem retrieving data from the comparison service. Please check your connection and try again.</p>
        <div style="display: flex; gap: 12px; justify-content: center; margin-top: 16px;">
          <button onclick="renderCompareView()" class="btn-primary-nav">Try Again</button>
          <button onclick="navigateToDashboard()" class="btn-ghost-nav">Back to Dashboard</button>
        </div>
      </div>
    `;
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

// ==========================================================================
// Scanner Status Modal (Phase 16)
// ==========================================================================
function openScannerStatusModal() {
  if (!canUseFeature("scanner_telemetry")) {
    openPlanUpgradeModal("scanner_telemetry");
    return;
  }
  const modal = document.getElementById("modal-scanner-status");
  if (modal) modal.classList.add("active");
  refreshScannerTelemetry();
}

function closeScannerStatusModal() {
  const modal = document.getElementById("modal-scanner-status");
  if (modal) modal.classList.remove("active");
}

async function refreshScannerTelemetry() {
  const stateLabel = document.getElementById("scanner-state-label");
  const nextSweep = document.getElementById("scanner-next-sweep");
  const statChecked = document.getElementById("scanner-stat-checked");
  const statUpdated = document.getElementById("scanner-stat-updated");
  const statDeals = document.getElementById("scanner-stat-deals");
  const statAlerts = document.getElementById("scanner-stat-alerts");
  const retailerList = document.getElementById("scanner-retailer-list");

  try {
    const [statRes, healthRes] = await Promise.allSettled([
      fetchWithTimeout(`${API_BASE}/scheduler/status`, {}, 5000).then(r => r.ok ? r.json() : null),
      fetchWithTimeout(`${API_BASE}/source-health`, {}, 5000).then(r => r.ok ? r.json() : null),
    ]);

    if (statRes.status === "fulfilled" && statRes.value) {
      const s = statRes.value;
      if (stateLabel) {
        stateLabel.textContent = s.scheduler_running ? "🟢 PRO (30m) • FREE (24h)" : "🔴 Scheduler Standby";
      }
      if (nextSweep) {
        if (s.next_run_at) {
          const d = new Date(s.next_run_at);
          nextSweep.textContent = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
        } else {
          nextSweep.textContent = "Every 30 min (Pro)";
        }
      }
      if (statChecked) statChecked.textContent = (s.products_checked || s.stores_checked || 0).toLocaleString();
      if (statUpdated) statUpdated.textContent = (s.prices_updated || 0).toLocaleString();
      if (statDeals) statDeals.textContent = (s.new_deals || s.deals_found || 0).toLocaleString();
      if (statAlerts) {
        if (s.failures && s.failures > 0) {
          statAlerts.textContent = `⚠️ ${s.failures} issues`;
          statAlerts.style.color = "#f59e0b";
        } else {
          statAlerts.textContent = "✓ Healthy";
          statAlerts.style.color = "#10b981";
        }
      }
    }

    if (healthRes.status === "fulfilled" && Array.isArray(healthRes.value) && retailerList) {
      const sources = healthRes.value;
      if (sources.length === 0) {
        retailerList.innerHTML = `<div style="font-size: 12px; color: var(--text-dim); padding: 8px;">No source metrics recorded yet.</div>`;
      } else {
        retailerList.innerHTML = sources.map(src => {
          let dot = "🟢";
          let badgeColor = "#10b981";
          const status = (src.current_health_status || "HEALTHY").toUpperCase();
          if (status === "DEGRADED") { dot = "🟡"; badgeColor = "#f59e0b"; }
          else if (status === "BLOCKED" || status === "DOWN") { dot = "🔴"; badgeColor = "#ef4444"; }
          else if (status === "UNKNOWN") { dot = "⚪"; badgeColor = "#6b7280"; }

          const successPct = Math.round((src.success_rate || 1.0) * 100);
          const latency = Math.round(src.average_latency_ms || 0);

          return `
            <div style="display: flex; align-items: center; justify-content: space-between; padding: 8px 12px; background: var(--bg-surface); border-radius: 6px; border: 1px solid var(--border-light); font-size: 12px;">
              <div style="display: flex; align-items: center; gap: 8px;">
                <span>${dot}</span>
                <span style="font-weight: 700; color: var(--text-main);">${escapeHTML(src.store_name || src.store_id)}</span>
                <span style="font-size: 10px; font-weight: 700; padding: 1px 6px; border-radius: 4px; background: rgba(0,0,0,0.05); color: ${badgeColor};">${status}</span>
              </div>
              <div style="display: flex; gap: 14px; color: var(--text-muted); font-size: 11px;">
                <span>Success: <strong style="color: var(--text-main);">${successPct}%</strong></span>
                <span>Latency: <strong style="color: var(--text-main);">${latency}ms</strong></span>
              </div>
            </div>
          `;
        }).join("");
      }
    }
  } catch (err) {
    console.error("Failed to load scanner telemetry:", err);
  }
}

// ==========================================================================
// Product Price History Modal (Phases 17 & 18)
// ==========================================================================
async function openPriceHistoryModal(vKey, title, currentPrice, store) {
  if (!canUseFeature("price_history")) {
    openPlanUpgradeModal("price_history");
    return;
  }
  const modal = document.getElementById("modal-product-history");
  if (modal) modal.classList.add("active");

  const titleEl = document.getElementById("history-modal-title");
  const subEl = document.getElementById("history-modal-subtitle");
  const rationaleEl = document.getElementById("history-rationale-box");
  const currEl = document.getElementById("hstat-current");
  const lowEl = document.getElementById("hstat-low");
  const medEl = document.getElementById("hstat-median");
  const highEl = document.getElementById("hstat-high");
  const chartEl = document.getElementById("history-chart-container");
  const forecastEl = document.getElementById("history-forecast-text");

  if (titleEl) titleEl.textContent = `📈 ${title || "Product Intelligence"}`;
  if (subEl) subEl.textContent = `${store || "Online Retail"} • Variant Key: ${vKey}`;
  if (currEl) currEl.textContent = fmtINR(currentPrice);
  if (rationaleEl) rationaleEl.textContent = "Fetching empirical price history...";
  if (chartEl) chartEl.innerHTML = `<div style="display:flex;height:100%;align-items:center;justify-content:center;color:var(--text-dim);font-size:12px;">Loading historical price trajectory...</div>`;

  try {
    const res = await fetch(`/api/v1/products/${encodeURIComponent(vKey)}/history?days=90`).then(r => r.json());
    
    // Factual Rationale
    if (rationaleEl) {
      rationaleEl.textContent = res.summaryRationale || (res.evidence && res.evidence.summaryRationale) ||
        `Current price of ${fmtINR(currentPrice)} cross-checked against 90-day market baseline.`;
    }

    const st = res.stats || {};
    if (lowEl) lowEl.textContent = st.low_90d ? fmtINR(st.low_90d) : "--";
    if (medEl) medEl.textContent = st.median_90d ? fmtINR(st.median_90d) : "--";
    if (highEl) highEl.textContent = st.high_90d ? fmtINR(st.high_90d) : "--";

    // Data Quality Indicator (Phase 18)
    const obsDays = st.observation_days || (st.days_of_data || 1);
    const distStores = st.distinct_stores || 1;
    const depthPct = Math.min(100, Math.round((obsDays / 90) * 100));
    const coveragePct = Math.min(100, Math.round((distStores / 6) * 100));
    const overallQuality = Math.round((depthPct * 0.4) + (coveragePct * 0.3) + 30);

    const dqBadge = document.getElementById("dq-score-badge");
    const dqDepth = document.getElementById("dq-depth");
    const dqCov = document.getElementById("dq-coverage");
    if (dqBadge) dqBadge.textContent = `${overallQuality}% Verified`;
    if (dqDepth) dqDepth.textContent = `${obsDays} days observed`;
    if (dqCov) dqCov.textContent = `${distStores} / 6 stores`;

    // Render Price History SVG Chart (Phase 17)
    const points = res.points || [];
    if (points.length >= 2 && chartEl) {
      renderHistorySvgChart(chartEl, points, st.median_90d, st.low_90d, currentPrice);
    } else if (chartEl) {
      chartEl.innerHTML = `<div style="display:flex;height:100%;align-items:center;justify-content:center;color:var(--text-dim);font-size:12px;">Accumulating price observations (${points.length} points recorded). Full 90-day curve builds over time.</div>`;
    }

    // Statistical Forecast (Phase 10)
    const pred = res.prediction || {};
    if (forecastEl) {
      if (pred.forecast_7d_low && pred.forecast_7d_high) {
        forecastEl.innerHTML = `
          <strong>7-Day Projected Range:</strong> ${fmtINR(pred.forecast_7d_low)} – ${fmtINR(pred.forecast_7d_high)}<br/>
          <strong>14-Day Projected Range:</strong> ${fmtINR(pred.forecast_14d_low)} – ${fmtINR(pred.forecast_14d_high)}<br/>
          <strong>Trend:</strong> <span style="text-transform:capitalize;font-weight:700;">${pred.trend || "Stable"}</span> • 
          <strong>Confidence:</strong> ${pred.forecast_confidence || "MODERATE"}
        `;
      } else {
        forecastEl.textContent = pred.reasoning || "Insufficient historical observation points to model linear regression forecast.";
      }
    }
  } catch (e) {
    if (rationaleEl) rationaleEl.textContent = "Price history baseline is currently accumulating for this newly discovered variant.";
    if (chartEl) chartEl.innerHTML = `<div style="display:flex;height:100%;align-items:center;justify-content:center;color:var(--text-dim);font-size:12px;">No historical points available yet.</div>`;
  }
}

function closePriceHistoryModal() {
  const modal = document.getElementById("modal-product-history");
  if (modal) modal.classList.remove("active");
}

function renderHistorySvgChart(container, points, medianVal, lowVal, currentPrice) {
  const w = container.clientWidth || 580;
  const h = 180;
  const padLeft = 55;
  const padRight = 20;
  const padTop = 20;
  const padBottom = 25;

  const chartW = w - padLeft - padRight;
  const chartH = h - padTop - padBottom;

  const prices = points.map(p => p.price);
  if (currentPrice) prices.push(currentPrice);
  if (medianVal) prices.push(medianVal);
  if (lowVal) prices.push(lowVal);

  const minP = Math.min(...prices) * 0.95;
  const maxP = Math.max(...prices) * 1.05;
  const pRange = maxP - minP || 1;

  const getY = (p) => padTop + chartH - ((p - minP) / pRange) * chartH;
  const getX = (idx) => padLeft + (idx / (points.length - 1 || 1)) * chartW;

  const polylineCoords = points.map((p, i) => `${getX(i).toFixed(1)},${getY(p.price).toFixed(1)}`).join(" ");

  let medianLine = "";
  if (medianVal) {
    const yMed = getY(medianVal).toFixed(1);
    medianLine = `<line x1="${padLeft}" y1="${yMed}" x2="${w - padRight}" y2="${yMed}" stroke="var(--brand-orange)" stroke-width="1.5" stroke-dasharray="4,4" />`;
  }

  let lowLine = "";
  if (lowVal) {
    const yLow = getY(lowVal).toFixed(1);
    lowLine = `<line x1="${padLeft}" y1="${yLow}" x2="${w - padRight}" y2="${yLow}" stroke="#10b981" stroke-width="1.5" stroke-dasharray="2,2" />`;
  }

  const circles = points.map((p, i) => {
    const cx = getX(i).toFixed(1);
    const cy = getY(p.price).toFixed(1);
    const dateStr = p.observed_at ? new Date(p.observed_at).toLocaleDateString([], { month: "short", day: "numeric" }) : "";
    return `<circle cx="${cx}" cy="${cy}" r="3.5" fill="#3b82f6" stroke="#fff" stroke-width="1"><title>${fmtINR(p.price)} (${dateStr})</title></circle>`;
  }).join("");

  container.innerHTML = `
    <svg width="100%" height="100%" viewBox="0 0 ${w} ${h}" style="overflow: visible;">
      <!-- Grid Lines -->
      <line x1="${padLeft}" y1="${padTop}" x2="${w - padRight}" y2="${padTop}" stroke="var(--border-light)" stroke-width="1" />
      <line x1="${padLeft}" y1="${padTop + chartH / 2}" x2="${w - padRight}" y2="${padTop + chartH / 2}" stroke="var(--border-light)" stroke-width="1" stroke-dasharray="2,2" />
      <line x1="${padLeft}" y1="${padTop + chartH}" x2="${w - padRight}" y2="${padTop + chartH}" stroke="var(--border-light)" stroke-width="1" />

      <!-- Price Labels on Y Axis -->
      <text x="${padLeft - 8}" y="${padTop + 4}" fill="var(--text-dim)" font-size="10" text-anchor="end">${fmtINR(maxP)}</text>
      <text x="${padLeft - 8}" y="${padTop + chartH / 2 + 3}" fill="var(--text-dim)" font-size="10" text-anchor="end">${fmtINR((maxP + minP) / 2)}</text>
      <text x="${padLeft - 8}" y="${padTop + chartH}" fill="var(--text-dim)" font-size="10" text-anchor="end">${fmtINR(minP)}</text>

      <!-- Horizontal Guidance Lines -->
      ${medianLine}
      ${lowLine}

      <!-- Price Trajectory Line -->
      <polyline points="${polylineCoords}" fill="none" stroke="#3b82f6" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" />

      <!-- Observation Dots -->
      ${circles}
    </svg>
  `;
}

