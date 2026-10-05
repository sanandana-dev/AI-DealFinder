import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

// Read the actual app.js source to ensure we test the genuine production code
const appJsPath = fs.existsSync(path.resolve('frontend/app.js'))
  ? path.resolve('frontend/app.js')
  : path.resolve('dealfinder/frontend/app.js');
const appJsCode = fs.readFileSync(appJsPath, 'utf8');

// Build an isolated evaluation sandbox that mimics browser environment
function createSandbox(initialPlan = 'free') {
  let currentPlan = initialPlan;
  const localStorageMock = {
    getItem: (key) => {
      if (key === 'dealfinder_auth_user') {
        return JSON.stringify({ email: `${currentPlan}@gmail.com`, plan: currentPlan });
      }
      return null;
    },
    setItem: () => {},
    removeItem: () => {},
  };

  const elements = {};
  function getOrCreateElement(id) {
    if (!elements[id]) {
      elements[id] = {
        id,
        style: {},
        classList: {
          classes: new Set(),
          add(c) { this.classes.add(c); },
          remove(c) { this.classes.delete(c); },
          contains(c) { return this.classes.has(c); },
        },
        innerHTML: '',
        textContent: '',
        title: '',
        disabled: false,
        querySelector: () => null,
        querySelectorAll: () => [],
      };
    }
    return elements[id];
  }

  const documentMock = {
    addEventListener: () => {},
    getElementById: (id) => getOrCreateElement(id),
    querySelector: (sel) => {
      if (sel.startsWith('#')) return getOrCreateElement(sel.slice(1));
      if (sel.includes('.scanner-pill')) return getOrCreateElement('scanner-pill');
      return null;
    },
    querySelectorAll: () => [],
    createElement: (tag) => ({
      tagName: tag,
      style: {},
      classList: { add: () => {}, remove: () => {} },
    }),
  };

  const context = {
    window: {
      location: { hash: '#dashboard', search: '', protocol: 'http:', origin: 'http://127.0.0.1:5173', port: '5173' },
      addEventListener: () => {},
      scrollTo: () => {},
    },
    document: documentMock,
    localStorage: localStorageMock,
    sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    setTimeout: (fn) => setTimeout(fn, 0),
    setInterval: () => 1,
    clearInterval: () => {},
    clearTimeout: () => {},
    fetch: async () => ({ ok: true, json: async () => ({}) }),
    AbortController: globalThis.AbortController,
    console: { log: () => {}, warn: () => {}, error: () => {}, debug: () => {} },
    showToast: () => {},
    elements,
  };

  // Evaluate app.js inside this sandbox
  const fn = new Function(...Object.keys(context), `
    ${appJsCode}
    return {
      FEATURE_ACCESS,
      FEATURE_TITLES,
      getCurrentPlan,
      canUseFeature,
      canAccess,
      renderDealCard,
      renderRadarCard,
      openPlanUpgradeModal,
      closePlanUpgradeModal,
      syncPlanUI,
      AppState,
      elements,
    };
  `);

  const res = fn(...Object.values(context));
  res.setPlan = (p) => {
    currentPlan = p;
    if (res.AppState) {
      res.AppState.currentUser = { email: `${p}@gmail.com`, plan: p };
    }
  };
  return res;
}

test('Free Tier Gating & Permission Matrix Test Suite', async (t) => {

  await t.test('Plan Detection: correctly reads current plan', () => {
    const sandboxFree = createSandbox('free');
    assert.equal(sandboxFree.getCurrentPlan(), 'free');

    const sandboxPro = createSandbox('pro');
    assert.equal(sandboxPro.getCurrentPlan(), 'pro');

    const sandboxUltra = createSandbox('ultra');
    assert.equal(sandboxUltra.getCurrentPlan(), 'ultra');
  });

  await t.test('Permission System: FREE user access rules', () => {
    const app = createSandbox('free');

    // 1. Basic search features MUST be allowed
    assert.equal(app.canUseFeature('search'), true, 'Free can use search');
    assert.equal(app.canUseFeature('search_bar'), true, 'Free can use search bar');
    assert.equal(app.canUseFeature('natural_search'), true, 'Free can use natural language search');
    assert.equal(app.canUseFeature('category_search'), true, 'Free can use category search');
    assert.equal(app.canUseFeature('search_results'), true, 'Free can view search results');
    assert.equal(app.canUseFeature('product_details'), true, 'Free can view product details');
    assert.equal(app.canUseFeature('deal_search'), true, 'Free can search deals');

    // 2. All premium features MUST be locked
    assert.equal(app.canUseFeature('price_history'), false, 'Free cannot access price_history');
    assert.equal(app.canUseFeature('price_prediction'), false, 'Free cannot access price_prediction');
    assert.equal(app.canUseFeature('deal_score'), false, 'Free cannot access deal_score');
    assert.equal(app.canUseFeature('verdict'), false, 'Free cannot access verdict');
    assert.equal(app.canUseFeature('ai_deal_analysis'), false, 'Free cannot access ai_deal_analysis');
    assert.equal(app.canUseFeature('fake_discount_detection'), false, 'Free cannot access fake_discount_detection');
    assert.equal(app.canUseFeature('cheaper_elsewhere'), false, 'Free cannot access cheaper_elsewhere');
    assert.equal(app.canUseFeature('compare'), false, 'Free cannot access compare');
    assert.equal(app.canUseFeature('product_comparison'), false, 'Free cannot access product_comparison');
    assert.equal(app.canUseFeature('watchlist'), false, 'Free cannot access watchlist');
    assert.equal(app.canUseFeature('price_alerts'), false, 'Free cannot access price_alerts');
    assert.equal(app.canUseFeature('ai_assistant'), false, 'Free cannot access ai_assistant');
    assert.equal(app.canUseFeature('deal_radar'), false, 'Free cannot access deal_radar');
    assert.equal(app.canUseFeature('deal_checker'), false, 'Free cannot access deal_checker');
    assert.equal(app.canUseFeature('investigate'), false, 'Free cannot access investigate');
    assert.equal(app.canUseFeature('scanner_telemetry'), false, 'Free cannot access scanner_telemetry');
  });

  await t.test('Permission System: PRO & ULTRA user access rules', () => {
    const appPro = createSandbox('pro');
    assert.equal(appPro.canUseFeature('search'), true);
    assert.equal(appPro.canUseFeature('price_history'), true);
    assert.equal(appPro.canUseFeature('deal_score'), true);
    assert.equal(appPro.canUseFeature('compare'), true);
    assert.equal(appPro.canUseFeature('watchlist'), true);
    assert.equal(appPro.canUseFeature('ai_assistant'), true);
    assert.equal(appPro.canUseFeature('deal_radar'), true);
    assert.equal(appPro.canUseFeature('deal_checker'), true);
    assert.equal(appPro.canUseFeature('investigate'), true);

    const appUltra = createSandbox('ultra');
    assert.equal(appUltra.canUseFeature('search'), true);
    assert.equal(appUltra.canUseFeature('price_history'), true);
    assert.equal(appUltra.canUseFeature('priority_scanning'), true);
  });

  await t.test('Card Renderer: FREE user sees locked badges and modal triggers', () => {
    const app = createSandbox('free');

    const testDeal = {
      product_title: 'Sony WH-1000XM5 Wireless Headphones',
      price: 24990,
      mrp: 34990,
      displayed_discount_pct: 29,
      verified_discount_pct: 18,
      deal_score: 88,
      recommendation: 'BUY_NOW',
      store: 'Amazon',
      url: 'https://amazon.in/dp/example',
      variant_key: 'sony-xm5|amazon',
      cheapest_elsewhere_savings: 1500,
      cheapest_elsewhere_store: 'Croma',
    };

    const html = app.renderDealCard(testDeal);

    // 1. Basic search results information MUST still be visible
    assert.match(html, /Sony WH-1000XM5/);
    assert.match(html, /₹24,990/);
    assert.match(html, /Buy at Amazon/);

    // 2. Deal Score & Verdict row MUST appear locked
    assert.match(html, /score-text-locked/);
    assert.match(html, /Deal Score: 🔒 <span class="badge-lock-text">Pro<\/span>/);
    assert.match(html, /verdict-locked/);
    assert.match(html, /🔒 Locked/);
    assert.match(html, /openPlanUpgradeModal\('deal_score'\)/);

    // 3. Fake Discount Detector MUST appear locked
    assert.match(html, /discount-detector-locked/);
    assert.match(html, /🔒 Verified Discount \(Pro\)/);
    assert.match(html, /openPlanUpgradeModal\('fake_discount_detection'\)/);

    // 4. Cheaper Elsewhere alert MUST appear locked
    assert.match(html, /cheaper-banner-locked/);
    assert.match(html, /Store Arbitrage Alert 🔒 \(Pro\)/);
    assert.match(html, /openPlanUpgradeModal\('cheaper_elsewhere'\)/);

    // 5. Card Footer action buttons MUST display lock icons and call upgrade modal
    assert.match(html, /📈<span class="btn-lock-mini">🔒<\/span>/);
    assert.match(html, /openPlanUpgradeModal\('price_history'\)/);

    assert.match(html, /🔔<span class="btn-lock-mini">🔒<\/span>/);
    assert.match(html, /openPlanUpgradeModal\('price_alerts'\)/);

    assert.match(html, /btn-compare-locked/);
    assert.match(html, /\+ Compare 🔒/);
    assert.match(html, /openPlanUpgradeModal\('compare'\)/);
  });

  await t.test('Card Renderer: PRO user sees completely unlocked deal score and action buttons', () => {
    const app = createSandbox('pro');

    const testDeal = {
      product_title: 'Sony WH-1000XM5 Wireless Headphones',
      price: 24990,
      mrp: 34990,
      displayed_discount_pct: 29,
      verified_discount_pct: 18,
      deal_score: 88,
      recommendation: 'BUY_NOW',
      store: 'Amazon',
      url: 'https://amazon.in/dp/example',
      variant_key: 'sony-xm5|amazon',
    };

    const html = app.renderDealCard(testDeal);

    // Unlocked Deal Score & BUY NOW pill
    assert.match(html, /Deal Score: 88 \/ 100/);
    assert.match(html, /verdict-buy/);
    assert.match(html, /BUY NOW/);
    assert.doesNotMatch(html, /score-text-locked/);
    assert.doesNotMatch(html, /🔒 Locked/);

    // Regular buttons without locks
    assert.match(html, /openPriceHistoryModal/);
    assert.doesNotMatch(html, /btn-icon-locked/);
    assert.match(html, /\+ Compare/);
    assert.doesNotMatch(html, /\+ Compare 🔒/);
  });

  await t.test('Radar Card: FREE user sees locked state with CTA', () => {
    const app = createSandbox('free');
    const ev = { variant_key: 'Apple iPhone 15|Amazon', event_type: 'stddev_drop', magnitude: 2.8, created_at: new Date().toISOString() };
    const html = app.renderRadarCard(ev);

    assert.match(html, /radar-card-locked/);
    assert.match(html, /🔒/);
    assert.match(html, /openPlanUpgradeModal\('deal_radar'\)/);
    assert.match(html, /Unlock Deal Radar \(Pro\)/);
  });

  await t.test('Upgrade Modal: sets clean banner and checklist on feature click', () => {
    const app = createSandbox('free');

    // Trigger modal for price_history
    app.openPlanUpgradeModal('price_history');

    const banner = app.elements['plan-upgrade-locked-banner'];
    assert.equal(banner.style.display, 'block');

    const titleEl = app.elements['locked-feature-title'];
    assert.match(titleEl.textContent, /Price History/);

    const subEl = app.elements['locked-feature-subtitle'];
    assert.equal(subEl.textContent, 'This feature is available on Pro and Ultra plans.');

    // Close modal
    app.closePlanUpgradeModal();
    const modal = app.elements['modal-plan-upgrade'];
    assert.equal(modal.style.display, 'none');
  });

  await t.test('Navigation Sync: FREE tier renders 🔒 indicators, PRO tier clears them', () => {
    const app = createSandbox('free');
    app.syncPlanUI();

    const navAsk = app.elements['nav-link-ask'];
    assert.match(navAsk.innerHTML, /🧠 Ask DealFinder <span class="nav-lock">🔒<\/span>/);

    const navRadar = app.elements['nav-link-radar'];
    assert.match(navRadar.innerHTML, /Deal Radar <span class="nav-lock">🔒<\/span>/);

    const navWatchlist = app.elements['nav-link-watchlist'];
    assert.match(navWatchlist.innerHTML, /Watchlist <span class="nav-lock">🔒<\/span>/);

    const navCompare = app.elements['nav-link-compare'];
    assert.match(navCompare.innerHTML, /Compare <span class="nav-lock">🔒<\/span>/);

    // Switch to PRO
    app.setPlan('pro');
    app.syncPlanUI();

    assert.equal(navAsk.innerHTML, '🧠 Ask DealFinder');
    assert.equal(navRadar.innerHTML, 'Deal Radar');
    assert.equal(navWatchlist.innerHTML, 'Watchlist');
    assert.equal(navCompare.innerHTML, 'Compare');
  });

});
