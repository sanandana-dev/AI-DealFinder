import { describe, it } from 'node:test';
import assert from 'node:assert';
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);

const {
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
} = require('../frontend/investigate.js');

describe('Deal Investigation Frontend Pure Functions', () => {

  describe('Security & Escaping', () => {
    it('escapes dangerous HTML characters in dynamic strings', () => {
      const malicious = '<script>alert("xss")</script>&foo=\'bar\'';
      const escaped = escapeHTML(malicious);
      assert.strictEqual(escaped.includes('<script>'), false);
      assert.strictEqual(escaped.includes('&lt;script&gt;'), true);
      assert.strictEqual(escaped.includes('&quot;xss&quot;'), true);
      assert.strictEqual(escaped.includes('&#39;bar&#39;'), true);
      assert.strictEqual(escaped.includes('&amp;foo='), true);
    });

    it('handles null and undefined gracefully in escapeHTML and fmtINR', () => {
      assert.strictEqual(escapeHTML(null), '');
      assert.strictEqual(escapeHTML(undefined), '');
      assert.strictEqual(fmtINR(null), '₹—');
      assert.strictEqual(fmtINR(undefined), '₹—');
      assert.strictEqual(fmtINR(NaN), '₹—');
    });

    it('escapes injected script in product title', () => {
      const state = {
        result: {
          product: {
            title: '<script>alert("hack")</script> iPhone 15',
            store_id: 'amazon_in',
            price: 79999,
            mrp: 89999,
            provenance: { price: 'OBSERVED' }
          }
        }
      };
      const html = renderProduct(state);
      assert.strictEqual(html.includes('<script>'), false);
      assert.strictEqual(html.includes('&lt;script&gt;alert(&quot;hack&quot;)&lt;/script&gt; iPhone 15'), true);
    });
  });

  describe('renderStages', () => {
    it('renders initial detected running state', () => {
      const html = renderStages({ stage: 'detected', status: 'running' });
      assert.strictEqual(html.includes('investigate-stepper'), true);
      assert.strictEqual(html.includes('URL Verified'), true);
      assert.strictEqual(html.includes('stepper-item active'), true);
    });

    it('renders completed state with checkmarks', () => {
      const html = renderStages({ stage: 'analysis', status: 'completed' });
      assert.strictEqual(html.includes('stepper-item completed'), true);
      assert.strictEqual(html.includes('✓'), true);
    });

    it('renders failed state with cross indicator', () => {
      const html = renderStages({ stage: 'detected', status: 'failed', error: 'invalid_url' });
      assert.strictEqual(html.includes('stepper-item failed'), true);
      assert.strictEqual(html.includes('✕'), true);
    });
  });

  describe('renderProduct', () => {
    it('renders skeleton when product data is null', () => {
      const html = renderProduct({ stage: 'detected', result: null });
      assert.strictEqual(html.includes('skeleton-box'), true);
    });

    it('renders observed product price, MRP, and discount', () => {
      const state = {
        result: {
          product: {
            title: 'Samsung Galaxy S24 Ultra 256GB',
            store_id: 'amazon_in',
            store_name: 'Amazon India',
            brand: 'Samsung',
            price: 129999,
            mrp: 134999,
            displayed_discount_pct: 4,
            availability: 'in_stock',
            seller_name: 'Appario Retail',
            product_rating: 4.6,
            review_count: 1420,
            provenance: { price: 'OBSERVED' }
          }
        }
      };
      const html = renderProduct(state);
      assert.strictEqual(html.includes('Samsung Galaxy S24 Ultra'), true);
      assert.strictEqual(html.includes('Appario Retail'), true);
      assert.strictEqual(html.includes('4.6'), true);
      assert.strictEqual(html.includes('OBSERVED'), true);
      assert.strictEqual(html.includes('₹1,29,999') || html.includes('129,999'), true);
    });

    it('renders unavailable status when source price could not be read', () => {
      const state = {
        result: {
          product: {
            title: 'Unparseable Product Page',
            store_id: 'flipkart',
            price: null,
            provenance: { price: 'UNAVAILABLE' }
          }
        }
      };
      const html = renderProduct(state);
      assert.strictEqual(html.includes('Price Unavailable'), true);
      assert.strictEqual(html.includes('UNAVAILABLE'), true);
    });
  });

  describe('renderStoreLadder', () => {
    it('renders parallel store comparison with SAME vs SIMILAR classification', () => {
      const state = {
        result: {
          product: { price: 60000 },
          stores: [
            {
              store_id: 'flipkart',
              store_name: 'Flipkart',
              state: 'AVAILABLE',
              match_class: 'SAME',
              match_confidence: 0.95,
              price: 58000,
              mrp: 65000,
              url: 'https://flipkart.com/p/123'
            },
            {
              store_id: 'croma',
              store_name: 'Croma',
              state: 'TIMEOUT',
              match_class: 'NONE',
              reason: 'Store request timed out',
              price: null
            }
          ]
        }
      };
      const html = renderStoreLadder(state);
      assert.strictEqual(html.includes('Flipkart'), true);
      assert.strictEqual(html.includes('Same Product'), true);
      assert.strictEqual(html.includes('cheaper'), true);
      assert.strictEqual(html.includes('Croma'), true);
      assert.strictEqual(html.includes('Store request timed out'), true);
      assert.strictEqual(html.includes('row-muted'), true);
    });
  });

  describe('renderHistory', () => {
    it('renders "Not enough historical data yet." when observed days < 3', () => {
      const state = {
        result: {
          history: {
            scope: 'store',
            windows: {
              '30d': {
                observed_days: 1,
                window_days: 30,
                sufficient: false
              }
            }
          }
        }
      };
      const html = renderHistory(state, '30d');
      assert.strictEqual(html.includes('Not enough historical data yet.'), true);
      assert.strictEqual(html.includes('1 of 30 days'), true);
    });

    it('renders empirical statistics when observed days >= 3', () => {
      const state = {
        result: {
          history: {
            scope: 'store',
            windows: {
              '30d': {
                observed_days: 14,
                window_days: 30,
                sufficient: true,
                avg: 31200,
                low: 29999,
                high: 34999,
                trend: 'falling'
              }
            }
          }
        }
      };
      const html = renderHistory(state, '30d');
      assert.strictEqual(html.includes('Average Price'), true);
      assert.strictEqual(html.includes('FALLING'), true);
      assert.strictEqual(html.includes('14 of 30 days'), true);
      assert.strictEqual(html.includes('Single-Store Historical Baseline'), true);
    });
  });

  describe('renderScore', () => {
    it('renders hatched "Not enough data" bars for null components without fabricating defaults', () => {
      const state = {
        result: {
          score: {
            total: 72.5,
            bands: 'Good',
            coverage: 0.70,
            components: [
              { name: 'price_position', value: 85.0, weight: 0.20 },
              { name: 'historical_range', value: null, weight: 0.20, note: 'Insufficient history' },
              { name: 'discount_credibility', value: 90.0, weight: 0.15 },
              { name: 'seller_rating', value: null, weight: 0.05, note: 'No verified seller rating' },
              { name: 'availability', value: 100.0, weight: 0.10 }
            ]
          }
        }
      };
      const html = renderScore(state);
      assert.strictEqual(html.includes('Good'), true);
      assert.strictEqual(html.includes('73'), true);
      assert.strictEqual(html.includes('hatched'), true);
      assert.strictEqual(html.includes('Not enough data'), true);
    });
  });

  describe('renderVerdict', () => {
    it('renders BUY_NOW verdict with positive evidence list', () => {
      const state = {
        result: {
          verdict: {
            decision: 'BUY_NOW',
            confidence: 88,
            evidence_level: 'strong',
            reasons: [
              { text: 'Current price is 12% below the observed 30-day average.', polarity: 'positive' },
              { text: 'Another store lists the same product INR 2,000 higher.', polarity: 'positive' }
            ]
          }
        }
      };
      const html = renderVerdict(state);
      assert.strictEqual(html.includes('verdict-buy_now'), true);
      assert.strictEqual(html.includes('BUY NOW'), true);
      assert.strictEqual(html.includes('88%'), true);
      assert.strictEqual(html.includes('strong'), true);
      assert.strictEqual(html.includes('Current price is 12% below'), true);
    });

    it('renders AVOID verdict with negative evidence list', () => {
      const state = {
        result: {
          verdict: {
            decision: 'AVOID',
            confidence: 85,
            evidence_level: 'moderate',
            reasons: [
              { text: 'A verified identical listing on another store is INR 4,500 cheaper.', polarity: 'negative' }
            ]
          }
        }
      };
      const html = renderVerdict(state);
      assert.strictEqual(html.includes('verdict-avoid'), true);
      assert.strictEqual(html.includes('AVOID'), true);
    });
  });

  describe('renderMrpFindings', () => {
    it('renders neutral evidence-backed MRP anomaly message without banned words', () => {
      const state = {
        result: {
          mrp_findings: [
            {
              code: 'MRP_INCREASE',
              severity: 'warning',
              message: 'Unusual MRP change detected: MRP increased by INR 10,000 (from INR 39,999 observed on 12 Sep to INR 49,999 now).'
            }
          ]
        }
      };
      const html = renderMrpFindings(state);
      assert.strictEqual(html.includes('MRP_INCREASE'), true);
      assert.strictEqual(html.includes('sev-warning'), true);
      assert.strictEqual(html.includes('Unusual MRP change detected'), true);
      assert.strictEqual(/fake|scam|fraud|dishonest|misleading/i.test(html), false);
    });
  });

  describe('renderError', () => {
    it('renders clear explanation for store_not_supported_yet', () => {
      const html = renderError({ error: 'store_not_supported_yet' });
      assert.strictEqual(html.includes('Store Recognized But Not Supported Yet'), true);
      assert.strictEqual(html.includes('Myntra, Ajio, or Meesho'), true);
    });

    it('renders clear explanation for invalid_url', () => {
      const html = renderError({ error: 'invalid_url' });
      assert.strictEqual(html.includes('Invalid Product URL'), true);
    });
  });
});
