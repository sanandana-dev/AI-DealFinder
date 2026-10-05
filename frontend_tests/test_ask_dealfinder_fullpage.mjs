import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

const htmlPath = fs.existsSync(path.resolve('frontend/index.html'))
  ? path.resolve('frontend/index.html')
  : path.resolve('dealfinder/frontend/index.html');
const htmlContent = fs.readFileSync(htmlPath, 'utf8');

const appJsPath = fs.existsSync(path.resolve('frontend/app.js'))
  ? path.resolve('frontend/app.js')
  : path.resolve('dealfinder/frontend/app.js');
const appJsCode = fs.readFileSync(appJsPath, 'utf8');

test('Ask DealFinder Full-Page Product Experience Test Suite', async (t) => {

  await t.test('1. Home Page Search Bar: Ask DealFinder tabs are completely removed', () => {
    // Assert mode switch tabs and hero-suggestions-ask are absent from index.html
    assert.equal(htmlContent.includes('id="tab-mode-ask"'), false, 'tab-mode-ask must be removed from home page');
    assert.equal(htmlContent.includes('id="tab-mode-search"'), false, 'tab-mode-search must be removed from home page');
    assert.equal(htmlContent.includes('id="hero-suggestions-ask"'), false, 'hero-suggestions-ask must be removed from home page');

    // Instant search input is cleanly present
    assert.match(htmlContent, /id="hero-search-input"/, 'Hero search input must exist');
    assert.match(htmlContent, /placeholder="Search for any product \(iPhone 16, RTX 4060, or paste URL\)\.\.\."/);
  });

  await t.test('2. Navigation: #nav-link-ask navigates to #/ask-dealfinder', () => {
    assert.match(htmlContent, /<a href="#\/ask-dealfinder" class="nav-link" id="nav-link-ask">🧠 Ask DealFinder<\/a>/);
  });

  await t.test('3. Full-Page Structure: contains all required sections', () => {
    // 3.1 Hero Section
    assert.match(htmlContent, /class="ask-fullpage-hero"/);
    assert.match(htmlContent, /✨ Meet Ask DealFinder/);
    assert.match(htmlContent, /Your AI shopping assistant that helps you decide what to buy, where to buy it, and when to buy it\./);
    assert.match(htmlContent, /id="ask-page-search-input"/);
    assert.match(htmlContent, /Start Asking →/);
    assert.match(htmlContent, /Start Asking<\/button>/);
    assert.match(htmlContent, /Explore Features ↓<\/a>/);

    // 3.2 What Can I Ask Section
    assert.match(htmlContent, /class="ask-page-section ask-questions-section"/);
    assert.match(htmlContent, /What Can I Ask\?/);
    assert.match(htmlContent, /"Find the best phone under ₹30,000 for photography"/);
    assert.match(htmlContent, /"Find a gaming laptop under ₹60,000"/);
    assert.match(htmlContent, /"Is this ₹45,999 laptop actually a good deal\?"/);
    assert.match(htmlContent, /"Compare these two phones"/);
    assert.match(htmlContent, /"Find a similar product under ₹20,000"/);
    assert.match(htmlContent, /"Where can I get this product cheaper\?"/);
    assert.match(htmlContent, /"Should I buy this now or wait\?"/);
    assert.match(htmlContent, /"Find running shoes under ₹2,000"/);
    assert.match(htmlContent, /"Find a shirt for boys aged 9–10 under ₹500"/);

    // 3.3 What Ask DealFinder Can Do Section (All 9 Capabilities)
    assert.match(htmlContent, /id="ask-capabilities-section"/);
    assert.match(htmlContent, /What Ask DealFinder Can Do/);
    assert.match(htmlContent, /Find What You Need/);
    assert.match(htmlContent, /Compare Stores/);
    assert.match(htmlContent, /Is This Actually a Good Deal\?/);
    assert.match(htmlContent, /Buy Now or Wait\?/);
    assert.match(htmlContent, /Find Better Alternatives/);
    assert.match(htmlContent, /Compare Products/);
    assert.match(htmlContent, /Understand Reviews/);
    assert.match(htmlContent, /Track a Product/);
    assert.match(htmlContent, /Personalized Shopping/);

    // Capability visuals
    assert.match(htmlContent, /Advertised Discount/);
    assert.match(htmlContent, /Actual Price Advantage/);
    assert.match(htmlContent, /Consider Waiting/);
    assert.match(htmlContent, /✓ BUYERS LIKE/);
    assert.match(htmlContent, /⚠ COMMON CONCERNS/);

    // 3.4 From Search to Purchase (7 Steps)
    assert.match(htmlContent, /class="ask-page-section ask-journey-section"/);
    assert.match(htmlContent, /From Search to Purchase/);
    assert.match(htmlContent, /Tell Us What You Want/);
    assert.match(htmlContent, /Understand Requirements/);
    assert.match(htmlContent, /Search & Compare/);
    assert.match(htmlContent, /Analyze Price & Deal/);
    assert.match(htmlContent, /Find Alternatives/);
    assert.match(htmlContent, /Help You Decide/);
    assert.match(htmlContent, /Track the Product/);

    // 3.5 Real Examples Showcase
    assert.match(htmlContent, /class="ask-page-section ask-examples-section"/);
    assert.match(htmlContent, /See How It Works in Real Conversations/);
    assert.match(htmlContent, /I need a laptop under ₹60,000 for college and coding/);

    // 3.6 Interactive Workspace
    assert.match(htmlContent, /id="ask-workspace"/);
    assert.match(htmlContent, /id="ask-loading-container"/);
    assert.match(htmlContent, /id="ask-results-container"/);
    assert.match(htmlContent, /id="ask-requirements-box"/);
    assert.match(htmlContent, /id="ask-ai-section"/);
    assert.match(htmlContent, /id="ask-products-grid"/);

    // 3.7 Bottom CTA
    assert.match(htmlContent, /class="ask-page-section ask-bottom-cta"/);
    assert.match(htmlContent, /Ready to Shop Smarter\?/);
    assert.match(htmlContent, /Start Asking Now/);
  });

  await t.test('4. Client-side Controller & Routing logic in app.js', () => {
    // Verify routing detects #/ask-dealfinder and #/ask
    assert.match(appJsCode, /hash\.startsWith\("#\/ask-dealfinder"\) \|\| hash\.startsWith\("#\/ask"\)/);
    
    // Verify triggerAskDealFinder routes to #/ask-dealfinder
    assert.match(appJsCode, /#\/ask-dealfinder\?q=/);
    
    // Verify helper functions exist
    assert.match(appJsCode, /function handleAskPageSearchSubmit/);
    assert.match(appJsCode, /function triggerAskPagePrompt/);
    assert.match(appJsCode, /function focusAskInput/);
  });
});
