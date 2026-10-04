import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const rootDir = path.resolve(__dirname, "..");

test("Search Performance & Stability Suite", async (t) => {
  const indexHtml = fs.readFileSync(path.join(rootDir, "frontend", "index.html"), "utf-8");
  const styleCss = fs.readFileSync(path.join(rootDir, "frontend", "style.css"), "utf-8");
  const appJs = fs.readFileSync(path.join(rootDir, "frontend", "app.js"), "utf-8");

  await t.test("1. Search Forms: Clean single-submission hooks and button IDs", () => {
    assert.match(indexHtml, /<form id="hero-search-form"[^>]*onsubmit="handleHeroSearchSubmit\(event\);"/);
    assert.match(indexHtml, /<button type="submit" id="hero-search-submit-btn"/);
    assert.match(indexHtml, /<form id="category-search-form"[^>]*onsubmit="handleCategorySearchSubmit\(event\);"/);
    assert.match(indexHtml, /<button type="submit" id="category-search-submit-btn"/);
    
    // In app.js, initSearch must NOT attach duplicate submit listeners
    assert.doesNotMatch(appJs, /heroForm\.addEventListener\("submit"/);
    assert.doesNotMatch(appJs, /catForm\.addEventListener\("submit"/);
  });

  await t.test("2. Single Loading State & Animation Smoothing in style.css", () => {
    assert.match(styleCss, /\.search-loading-single/);
    assert.match(styleCss, /\.search-spinner-simple/);
    assert.match(styleCss, /\.btn-spinner-mini/);
    assert.match(styleCss, /\.hero-search-btn:disabled/);
    assert.match(styleCss, /\.load-more-deals-wrap/);
    assert.match(styleCss, /\.btn-load-more/);
    assert.match(styleCss, /\.search-error-state/);
    assert.match(styleCss, /\.btn-try-again/);

    // card-fade-in must not have translateY jitter
    const cardFadeMatch = styleCss.match(/@keyframes cardFadeIn\s*\{([^}]+)\}/);
    assert.ok(cardFadeMatch, "cardFadeIn keyframe found");
    assert.doesNotMatch(cardFadeMatch[1], /translateY/, "cardFadeIn does not produce translateY layout shift");
  });

  await t.test("3. Search Lifecycle & Button State in app.js", () => {
    assert.match(appJs, /function setSearchButtonsLoading\(isLoading\)/);
    assert.match(appJs, /function handleHeroSearchSubmit\(event\)/);
    assert.match(appJs, /function handleCategorySearchSubmit\(event\)/);
    assert.match(appJs, /function cancelActiveSearch\(/);
    assert.match(appJs, /function renderSearchResultsWithPagination\(container, deals\)/);
    assert.match(appJs, /function loadMoreSearchResults\(\)/);
  });

  await t.test("4. Request Cancellation & Stale Response Guard", () => {
    // Check generation counter & abort controller usage in executeNaturalSearch
    assert.match(appJs, /\+\+AppState\.activeSearchId/);
    assert.match(appJs, /new AbortController\(\)/);
    assert.match(appJs, /thisSearchId !== AppState\.activeSearchId/);
    assert.match(appJs, /setSearchButtonsLoading\(true\)/);
    assert.match(appJs, /setSearchButtonsLoading\(false\)/);
  });

  await t.test("5. Only ONE Loading State rendered during search", () => {
    // Check executeNaturalSearch renders only .search-loading-single
    assert.match(appJs, /search-loading-single/);
    assert.match(appJs, /search-spinner-simple/);
    // Stores chips and intent pills must be hidden during search
    assert.match(appJs, /storeChips\.style\.display = "none"/);
  });

  await t.test("6. Batch rendering & pagination for > 16 products", () => {
    assert.match(appJs, /currentSearchVisibleCount/);
    assert.match(appJs, /Show More Deals/);
    assert.match(appJs, /DocumentFragment/);
  });

  await t.test("7. Error state & recovery", () => {
    assert.match(appJs, /search-error-state/);
    assert.match(appJs, /Couldn't complete the search/);
    assert.match(appJs, /btn-try-again/);
  });
});
