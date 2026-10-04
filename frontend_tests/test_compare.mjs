import test from 'node:test';
import assert from 'node:assert/strict';

function fmtINR(num) {
  if (num === null || num === undefined || isNaN(num)) return "₹0";
  return "₹" + Number(num).toLocaleString("en-IN", { maximumFractionDigits: 0 });
}

function truncateText(str, maxLen = 30) {
  if (!str) return "";
  const s = String(str);
  if (s.length <= maxLen) return s;
  return s.substring(0, maxLen) + "…";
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

test('Compare Frontend Logic & Pure Helpers', async (t) => {

  await t.test('fmtINR currency formatting', () => {
    assert.equal(fmtINR(29999), '₹29,999');
    assert.equal(fmtINR(1499), '₹1,499');
    assert.equal(fmtINR(0), '₹0');
    assert.equal(fmtINR(null), '₹0');
    assert.equal(fmtINR(undefined), '₹0');
  });

  await t.test('truncateText truncates cleanly', () => {
    assert.equal(truncateText('Short title', 20), 'Short title');
    assert.equal(truncateText('This is a very long product title that needs truncation', 20), 'This is a very long …');
    assert.equal(truncateText('', 20), '');
    assert.equal(truncateText(null, 20), '');
  });

  await t.test('Selection Map prevents duplicates and enforces max 4', () => {
    const compareMap = new Map();

    function addProduct(vKey, data) {
      if (compareMap.has(vKey)) {
        return { success: false, reason: 'duplicate' };
      }
      if (compareMap.size >= 4) {
        return { success: false, reason: 'limit_reached' };
      }
      compareMap.set(vKey, data);
      return { success: true };
    }

    // Add Product A
    assert.equal(addProduct('pA', { title: 'Product A' }).success, true);
    // Duplicate Product A prevented
    assert.equal(addProduct('pA', { title: 'Product A' }).success, false);
    assert.equal(compareMap.size, 1);

    // Add Product B, C, D
    assert.equal(addProduct('pB', { title: 'Product B' }).success, true);
    assert.equal(addProduct('pC', { title: 'Product C' }).success, true);
    assert.equal(addProduct('pD', { title: 'Product D' }).success, true);
    assert.equal(compareMap.size, 4);

    // 5th product rejected
    const r5 = addProduct('pE', { title: 'Product E' });
    assert.equal(r5.success, false);
    assert.equal(r5.reason, 'limit_reached');
    assert.equal(compareMap.size, 4);

    // Removal
    compareMap.delete('pB');
    assert.equal(compareMap.size, 3);
    assert.equal(compareMap.has('pB'), false);
  });

  await t.test('Spec value rendering does not fabricate and displays "Not available"', () => {
    function renderSpecCell(val, isWinner) {
      if (!val || val === 'Not available') {
        return '<span class="spec-na">Not available</span>';
      }
      if (isWinner) {
        return `<span class="spec-highlight-winner">★ ${escapeHTML(val)}</span>`;
      }
      return escapeHTML(val);
    }

    assert.equal(renderSpecCell(null, false), '<span class="spec-na">Not available</span>');
    assert.equal(renderSpecCell(undefined, false), '<span class="spec-na">Not available</span>');
    assert.equal(renderSpecCell('Not available', false), '<span class="spec-na">Not available</span>');
    assert.equal(renderSpecCell('16GB', true), '<span class="spec-highlight-winner">★ 16GB</span>');
    assert.equal(renderSpecCell('8GB', false), '8GB');
  });

  await t.test('What\'s Different bullets rendering', () => {
    const diffs = [
      'Product B has 12GB RAM while A has 8GB.',
      'Product C is ₹1,000 cheaper than A.',
    ];

    const html = diffs.map(d => `<li class="compare-diff-item">${escapeHTML(d)}</li>`).join('');
    assert.ok(html.includes('12GB RAM'));
    assert.ok(html.includes('₹1,000 cheaper'));
  });

  await t.test('Session Storage synchronization preserves selections across reload', () => {
    let mockStorage = {};
    const storageKey = 'dealfinder_compare_selection';

    function saveSelection(map) {
      mockStorage[storageKey] = JSON.stringify(Array.from(map.values()));
    }

    function loadSelection() {
      const map = new Map();
      const raw = mockStorage[storageKey];
      if (raw) {
        const arr = JSON.parse(raw);
        for (const item of arr) {
          map.set(item.variant_key, item);
        }
      }
      return map;
    }

    const testMap = new Map();
    testMap.set('phone_a', { variant_key: 'phone_a', title: 'Phone A', price: 29999 });
    testMap.set('phone_b', { variant_key: 'phone_b', title: 'Phone B', price: 34999 });

    saveSelection(testMap);
    assert.ok(mockStorage[storageKey].includes('Phone A'));
    assert.ok(mockStorage[storageKey].includes('Phone B'));

    // Simulate page reload
    const restoredMap = loadSelection();
    assert.equal(restoredMap.size, 2);
    assert.equal(restoredMap.get('phone_a').price, 29999);
    assert.equal(restoredMap.get('phone_b').title, 'Phone B');
  });

  await t.test('At a Glance price list breakdown', () => {
    const priceList = [
      { variant_key: 'p1', title: 'Phone A', price: 29999 },
      { variant_key: 'p2', title: 'Phone B', price: 31499 },
      { variant_key: 'p3', title: 'Phone C', price: 28999 },
    ];

    const html = priceList.map(p => `
      <div class="glance-price-row">
        <span>${escapeHTML(p.title)}</span>
        <strong>${fmtINR(p.price)}</strong>
      </div>
    `).join('');

    assert.ok(html.includes('₹29,999'));
    assert.ok(html.includes('₹31,499'));
    assert.ok(html.includes('₹28,999'));
  });

});
