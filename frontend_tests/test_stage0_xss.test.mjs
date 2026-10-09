import test from 'node:test';
import assert from 'node:assert/strict';
import { escapeHTML, safeHref, renderDealCard, renderSearchProductCard } from '../frontend/js/render.js';

test('S0.1: escapeHTML escapes all dangerous characters', () => {
  const payload = `<script>alert(1)</script>" ' \` &`;
  const escaped = escapeHTML(payload);
  assert.ok(!escaped.includes('<script>'));
  assert.ok(!escaped.includes('"'));
  assert.ok(!escaped.includes("'"));
  assert.ok(!escaped.includes('`'));
  assert.ok(escaped.includes('&lt;script&gt;'));
  assert.ok(escaped.includes('&quot;'));
  assert.ok(escaped.includes('&#39;'));
  assert.ok(escaped.includes('&#96;'));
});

test('S0.1: safeHref only allows https URLs', () => {
  assert.equal(safeHref('javascript:alert(1)'), '#');
  assert.equal(safeHref('http://insecure.com'), '#');
  assert.equal(safeHref('data:text/html,boom'), '#');
  assert.equal(safeHref('vbscript:msgbox(1)'), '#');
  assert.equal(safeHref('//evil.com'), '#');
  assert.equal(safeHref(''), '#');
  assert.equal(safeHref(null), '#');
  assert.equal(safeHref('https://amazon.in/dp/B001'), 'https://amazon.in/dp/B001');
});

test('S0.1: renderDealCard and renderSearchProductCard produce no inline on* handlers', () => {
  const xssDeal = {
    title: `x'); alert(1);// <img src=x onerror=alert(2)> " ' \``,
    variant_key: `key" onclick="alert(3)" '`,
    product_id: `prod<script>alert(4)</script>`,
    url: 'javascript:alert(5)',
    image_url: 'javascript:alert(6)',
    store: `Store" onclick="alert(7)"`,
    price: 49999,
  };

  const dealHtml = renderDealCard(xssDeal);
  const searchHtml = renderSearchProductCard(xssDeal);

  for (const html of [dealHtml, searchHtml]) {
    // Assert no inline event handlers on any HTML tags: e.g. <tag ... onclick=... >
    // Regex matches any tag name followed by attributes where an attribute starts with on[a-zA-Z]+
    // (excluding occurrences inside other attribute values)
    const tagMatches = html.match(/<[a-zA-Z0-9]+(\s+[^>]*)?>/g) || [];
    for (const tag of tagMatches) {
      // Tokenize attributes of this tag: name="value" or name='value' or bare name
      const attrRegex = /([a-zA-Z0-9_-]+)(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?/g;
      let match;
      while ((match = attrRegex.exec(tag)) !== null) {
        const attrName = match[1].toLowerCase();
        if (attrName.startsWith('on')) {
          assert.fail(`Found inline event handler '${attrName}' on tag: ${tag}`);
        }
      }
    }

    // Assert javascript: is never in href or src
    assert.ok(!html.includes('href="javascript:'), 'javascript: found in href');
    assert.ok(!html.includes('src="javascript:'), 'javascript: found in src');

    // Assert no script tags injected
    assert.ok(!html.includes('<script>'));
    assert.ok(!html.includes('<img src=x'));
  }
});
