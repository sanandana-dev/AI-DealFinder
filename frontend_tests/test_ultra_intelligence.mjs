import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

const ROOT = fs.existsSync(path.resolve('frontend/app.js'))
  ? path.resolve('frontend')
  : path.resolve('dealfinder/frontend');
const appJsCode = fs.readFileSync(path.join(ROOT, 'app.js'), 'utf8');
const ultraJsCode = fs.readFileSync(path.join(ROOT, 'ultra.js'), 'utf8');

// --- app.js gating sandbox ---------------------------------------------------
function createAppSandbox(initialPlan = 'free') {
  let currentPlan = initialPlan;
  const localStorageMock = {
    getItem: (key) => {
      if (key === 'dealfinder_auth_user') {
        return JSON.stringify({ email: `${currentPlan}@gmail.com`, plan: currentPlan });
      }
      if (key === 'dealfinder_auth_token') return 'tok-' + currentPlan;
      return null;
    },
    setItem: () => {},
    removeItem: () => {},
  };
  const elements = {};
  const documentMock = {
    getElementById: (id) => {
      if (!elements[id]) elements[id] = { id, style: {}, classList: { add() {}, remove() {}, contains: () => false }, innerHTML: '', textContent: '', querySelector: () => null, querySelectorAll: () => [] };
      return elements[id];
    },
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener: () => {},
    createElement: () => ({ style: {} }),
    body: { appendChild: () => {} },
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
    setTimeout: (fn) => 0,
    setInterval: () => 1,
    clearInterval: () => {},
    clearTimeout: () => {},
    fetch: async () => ({ ok: true, json: async () => ({}) }),
    AbortController: globalThis.AbortController,
    console: { log: () => {}, warn: () => {}, error: () => {} },
    showToast: () => {},
    elements,
  };
  const fn = new Function(...Object.keys(context), `
    ${appJsCode}
    return { FEATURE_ACCESS, FEATURE_TITLES, getCurrentPlan, canUseFeature, AppState };
  `);
  const res = fn(...Object.values(context));
  res.setPlan = (p) => { currentPlan = p; if (res.AppState) res.AppState.currentUser = { email: p + '@gmail.com', plan: p }; };
  return res;
}

// --- ultra.js sandbox --------------------------------------------------------
function createUltraSandbox(initialPlan = 'free') {
  let currentPlan = initialPlan;
  const modules = { exports: {} };
  const window = {
    API_BASE: 'http://127.0.0.1:8000/api/v1',
    getCurrentPlan: () => currentPlan,
    FEATURE_TITLES: { ultra_intelligence: 'ULTRA Buyer Intelligence' },
    UltraIntelligence: undefined,
  };
  const context = {
    window,
    localStorage: {
      getItem: (key) => {
        if (key === 'dealfinder_auth_user') return JSON.stringify({ plan: currentPlan });
        if (key === 'dealfinder_auth_token') return 'tok-' + currentPlan;
        return null;
      },
      setItem: () => {},
      removeItem: () => {},
    },
    document: { getElementById: () => null, createElement: () => ({ style: {} }), body: { appendChild: () => {} } },
    module: modules,
    fetch: async () => ({ ok: true, status: 200, json: async () => ({}) }),
  };
  const fn = new Function(...Object.keys(context), `${ultraJsCode}`);
  fn(...Object.values(context));
  const u = modules.exports.UltraIntelligence;
  u.setPlan = (p) => { currentPlan = p; };
  u.debugWindow = window;
  return u;
}

test('ULTRA Buyer Intelligence Test Suite', async (t) => {

  await t.test('Gate matrix: ultra_intelligence is exclusive to ULTRA', () => {
    assert.deepEqual(createAppSandbox('free').FEATURE_ACCESS.ultra_intelligence, ['ultra']);
    const app = createAppSandbox('ultra');
    assert.equal(app.canUseFeature('ultra_intelligence'), true, 'ultra can use ultra_intelligence');
    app.setPlan('pro');
    assert.equal(app.canUseFeature('ultra_intelligence'), false, 'pro cannot use ultra_intelligence');
    app.setPlan('free');
    assert.equal(app.canUseFeature('ultra_intelligence'), false, 'free cannot use ultra_intelligence');
    assert.equal(app.FEATURE_TITLES.ultra_intelligence, 'ULTRA Buyer Intelligence');
  });

  await t.test('Plan detection: hasUltra() mirrors server plan, never trusts a checkbox', () => {
    const u = createUltraSandbox('free');
    assert.equal(u.hasUltra(), false);
    u.setPlan('pro');
    assert.equal(u.hasUltra(), false);
    u.setPlan('ultra');
    assert.equal(u.hasUltra(), true);
  });

  const intelPayload = {
    product: { name: 'Asus TUF Gaming Laptop', brand: 'Asus', specifications: { ram: '16GB', storage: '512GB SSD', gpu: 'RTX 4050' } },
    selected_offer: { offer_id: 'o1', store: 'Verified Store', listed_price: 64999, seller_name: 'Seller', seller_rating: 4.6 },
    configuration_verified: {
      overall_status: 'PARTIALLY_VERIFIED',
      compliance_status: 'PASS',
      fields: [
        { field: 'ram_min_gb', requirement: '16', found: '16GB', status: 'PASS' },
        { field: 'max_budget', requirement: '70000', found: '64999', status: 'PASS' },
      ],
    },
    spec_assurance_level: 'PARTIALLY_VERIFIED',
    eligibility_flags: {
      eligible: true,
      ineligible_for_recommendation: false,
      verified_fields: ['ram_min_gb'],
      violated_fields: [],
      unverified_fields: ['storage_min_gb'],
    },
    cost_intelligence: {
      listed_price: 64999,
      upfront_payable: 65448,
      potential_effective_cost: 63948,
      cost_profile_status: 'VERIFIED',
      unverified_components: [],
      instant_discounts: { total: 1000, items: [] },
      cashback: { effective_value: 1500 },
    },
    price_truth: { delta: 449, delta_kind: 'ABOVE_LISTED', explanation: 'Upfront payable is ₹449 above listed.' },
    policy_guard: {
      overall_policy_status: 'VERIFIED',
      dimensions: {
        warranty: { status: 'VERIFIED', detail: '12 months warranty' },
        returns: { status: 'VERIFIED', detail: '7-day return window' },
        seller_integrity: { status: 'VERIFIED', detail: "Seller 'Verified Store' rated 4.6/5" },
      },
    },
    alternative_finder: {
      explanation: 'Same-category variants within ±35% of the ₹64,999 reference price.',
      alternatives: [
        { name: 'Asus TUF F15', price: 68999, store: 'Seller 2', price_difference: 4000, match_status: 'REQUIREMENTS_MET' },
      ],
    },
    negotiation_intel: {
      levers: [{ id: 'verified_coupon', label: 'Verified coupon', amount: 1000, supporting_data: [] }],
      unavailable_levers: ['No verified cashback available'],
      timing: [{ signal: 'Price history signals entry point' }],
      targets: { recommended_entry_price: 63948, walkaway_price: 65448, listed_price: 64999 },
      summary: 'Informed buyer target around ₹63,948.',
    },
    recommendations: [
      { type: 'pricing', title: 'Advertised vs actual cost', detail: 'Upfront payable totals ₹65,448.', confidence: 'HIGH' },
    ],
  };

  await t.test('renderAskTurn: non-ultra sees a locked teaser, never intelligence', () => {
    const u = createUltraSandbox('pro');
    const html = u.renderAskTurn({ products: [{ name: 'X' }] }, 1);
    assert.match(html, /ultra-lock-card/);
    assert.doesNotMatch(html, /ULTRA Buyer Intelligence verified|Eligible/i);
    assert.doesNotMatch(html, /64999/);

    const uNoData = createUltraSandbox('free');
    assert.equal(uNoData.renderAskTurn({ summary: 'nothing in stock' }, 1), '');
    assert.equal(uNoData.renderAskTurn(null, 1), '');
  });

  await t.test('renderAskTurn: ultra renders the full panel from server data', () => {
    const u = createUltraSandbox('ultra');
    const html = u.renderAskTurn({ ...intelPayload, ultra_intelligence: intelPayload, products: [{ name: 'Asus TUF Gaming Laptop' }] }, 1);
    assert.match(html, /ultra-panel/);
    assert.match(html, /ULTRA Buyer Intelligence/);
    assert.match(html, /₹65,448/); // upfront payable rendered
    assert.match(html, /ELIGIBLE/);
    assert.match(html, /12 months warranty/);
    assert.match(html, /Asus TUF F15/);

    // No ultra_intelligence attached -> nothing rendered (server-gated absence)
    const u2 = createUltraSandbox('ultra');
    assert.equal(u2.renderAskTurn({ products: [{ name: 'X' }] }, 1), '');
  });

  await t.test('renderIntelligence: XSS in catalog text is escaped', () => {
    const u = createUltraSandbox('ultra');
    const evil = JSON.parse(JSON.stringify(intelPayload));
    evil.product.name = '<img src=x onerror=window.xss=1>';
    evil.alternative_finder.alternatives[0].name = '<script>bad()</script>';
    const html = u.renderIntelligence(evil, 'x1');
    assert.doesNotMatch(html, /<img src=x/);
    assert.doesNotMatch(html, /<script>/);
    assert.match(html, /&lt;img src=x onerror=window\.xss=1&gt;/);
  });

  await t.test('renderIntelligence: violation surfaces ineligibility', () => {
    const u = createUltraSandbox('ultra');
    const payload = JSON.parse(JSON.stringify(intelPayload));
    payload.eligibility_flags = {
      eligible: false,
      ineligible_for_recommendation: true,
      violated_fields: ['ram_min_gb'],
      unverified_fields: [],
      verified_fields: [],
    };
    payload.configuration_verified.overall_status = 'PARTIALLY_VERIFIED';
    const html = u.renderIntelligence(payload, 'viol');
    assert.match(html, /INELIGIBLE/);
    assert.match(html, /Violates <strong>ram min gb<\/strong>/);
  });

  await t.test('renderCostBlock: unknown fees render as unverified, never zero', () => {
    const u = createUltraSandbox('ultra');
    const html = u.renderCostBlock({
      listed_price: 20000,
      upfront_payable: 20000,
      potential_effective_cost: 20000,
      cost_profile_status: 'PARTIALLY_VERIFIED',
      unverified_components: ['delivery_fee', 'platform_fee'],
      instant_discounts: { total: 0 },
      cashback: { effective_value: 0 },
    });
    assert.match(html, /delivery_fee, platform_fee/);
    assert.match(html, /never assumed ₹0/);
  });
});