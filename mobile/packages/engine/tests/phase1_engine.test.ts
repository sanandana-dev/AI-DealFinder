import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import {
  canonicalTitle,
  computeDealScore,
  computeDiscountPct,
  computeHistoryStats,
  DEFAULT_FEATURE_FLAGS,
  DEFAULT_PARSER_CONFIG,
  detectFakeDiscount,
  discountTier,
  groupOffersIntoVariants,
  isValidProductUrl,
  looksBlocked,
  normalizeOfferSpecs,
  parseAjioSearchHtml,
  parseAmazonSearchHtml,
  parseCromaSearchHtml,
  parseFlipkartSearchHtml,
  parseMyntraSearchHtml,
  parsePrice,
  parseQuery,
  parseRelianceDigitalSearchHtml,
  parseSnapdealSearchHtml,
  parseTatacliqSearchHtml,
  specsConflict,
  validateFlagsConfig,
  validateImageUrl,
  validateParserConfig,
} from "../src/index.js";
import type { NormalizedOffer, RawOffer } from "../src/types.js";

const FIXTURES_DIR = resolve(__dirname, "../fixtures");

function makeNormOffer(title: string, storeId: string, price: number, mrp?: number | null): NormalizedOffer {
  const raw: RawOffer = {
    storeId,
    storeName: storeId,
    sourceTitle: title,
    url: `https://www.amazon.in/dp/B000${Math.floor(Math.random() * 999999)}`,
    rawPrice: price,
    mrp: mrp ?? null,
    currency: "INR",
    availability: "in_stock",
    extractionMethod: "css_selector",
  };
  return {
    storeId: raw.storeId,
    storeName: raw.storeName,
    sourceTitle: raw.sourceTitle,
    url: raw.url,
    finalPrice: raw.rawPrice,
    mrp: raw.mrp ?? null,
    currency: "INR",
    availability: "in_stock",
    rating: null,
    reviewCount: null,
    sku: null,
    gtinEan: null,
    imageUrl: null,
    extractionMethod: "css_selector",
    checkedAt: new Date("2026-11-29T10:00:00Z"),
    specs: normalizeOfferSpecs(raw),
    matchConfidence: 1,
    matchMethod: "new_variant",
  };
}

describe("Phase 1 — Engine Port (Normalize, Matching, Scoring, Parsers)", () => {
  it("validates product URLs and image URLs strictly", () => {
    expect(isValidProductUrl("https://www.amazon.in/dp/B0CHX1W1XY")).toBe(true);
    expect(isValidProductUrl("http://www.amazon.in/dp/B0CHX1W1XY")).toBe(false);
    expect(isValidProductUrl("https://localhost/dp/123")).toBe(false);
    expect(isValidProductUrl("https://127.0.0.1/dp/123")).toBe(false);

    expect(validateImageUrl("https://m.media-amazon.com/images/I/71xyz.jpg", "amazon_in")).toBe(true);
    expect(validateImageUrl("https://example.com/tracking_pixel.gif")).toBe(false);
    expect(validateImageUrl("data:image/png;base64,abc")).toBe(false);
  });

  it("parses Indian prices cleanly and rejects unavailable text", () => {
    expect(parsePrice("₹59,999")).toBe(59999);
    expect(parsePrice("Rs. 1,499.50")).toBe(1499.5);
    expect(parsePrice("Sold Out")).toBeNull();
    expect(parsePrice("894° Boat Rockerz")).toBeNull();
  });

  it("never merges 128GB and 256GB or RTX 4050 and RTX 4060", () => {
    const a128 = makeNormOffer("Apple iPhone 15 (128GB) - Black", "amazon_in", 65999);
    const a256 = makeNormOffer("Apple iPhone 15 (256GB) - Black", "flipkart", 75999);
    expect(specsConflict(a128.specs, a256.specs)).toContain("storage");
    expect(groupOffersIntoVariants([a128, a256])).toHaveLength(2);

    const g4050 = makeNormOffer("ASUS TUF Gaming F15 16GB RAM 512GB SSD RTX 4050", "amazon_in", 74990);
    const g4060 = makeNormOffer("ASUS TUF Gaming F15 16GB RAM 512GB SSD RTX 4060", "flipkart", 89990);
    expect(specsConflict(g4050.specs, g4060.specs)).toContain("gpu");
    expect(groupOffersIntoVariants([g4050, g4060])).toHaveLength(2);
  });

  it("merges identical variants across stores and formats canonical title", () => {
    const amz = makeNormOffer("Apple iPhone 15 128GB Black", "amazon_in", 65999);
    const flp = makeNormOffer("Apple iPhone 15 (Black, 128 GB)", "flipkart", 64999);
    const groups = groupOffersIntoVariants([amz, flp]);
    expect(groups).toHaveLength(1);
    expect(groups[0]).toHaveLength(2);
    expect(canonicalTitle(amz.specs, amz.sourceTitle)).toContain("Apple");
  });

  it("parses natural language queries like 'gaming laptop under 60k rtx 4050'", () => {
    const intent = parseQuery("gaming laptop under 60k rtx 4050 16gb ram");
    expect(intent.maxPrice).toBe(60000);
    expect(intent.category).toBe("laptops");
    expect(intent.useCase).toBe("gaming");
    expect(intent.requiredSpecs.gpu).toBe("RTX 4050");
    expect(intent.requiredSpecs.ram).toBe("16GB");
  });

  it("caps verdict at INSUFFICIENT_DATA without longitudinal history and detects fake discounts with history", () => {
    const offer = makeNormOffer("boAt Rockerz 450", "amazon_in", 1499, 3990);
    const emptyHist = computeHistoryStats([]);
    const scoreNoHist = computeDealScore(offer, emptyHist);
    expect(scoreNoHist.verdict).toBe("INSUFFICIENT_DATA");
    expect(scoreNoHist.score).toBeNull();
    expect(discountTier(computeDiscountPct(3990, 1499))).toBeNull();
    expect(discountTier(82)).toBe("80-89");

    const points = Array.from({ length: 16 }, (_, i) => ({
      observedAt: new Date(Date.UTC(2026, 10, i + 1)),
      price: 1200,
    }));
    const hist = computeHistoryStats(points);
    const fakeFlag = detectFakeDiscount(1499, 3990, hist);
    expect(fakeFlag.isFakeDiscount).toBe(true);
  });

  it("parses Amazon and Flipkart HTML fixtures cleanly", () => {
    const amazonHtml = readFileSync(resolve(FIXTURES_DIR, "amazon_search.html"), "utf-8");
    const amazonOffers = parseAmazonSearchHtml(amazonHtml, 5);
    expect(amazonOffers.length).toBeGreaterThan(0);
    expect(amazonOffers[0].rawPrice).toBeGreaterThan(0);
    expect(amazonOffers[0].url).toContain("amazon.in/dp/");

    const flipkartHtml = readFileSync(resolve(FIXTURES_DIR, "flipkart_search.html"), "utf-8");
    const flipkartOffers = parseFlipkartSearchHtml(flipkartHtml, 5);
    expect(flipkartOffers.length).toBeGreaterThan(0);
    expect(flipkartOffers[0].rawPrice).toBeGreaterThan(0);
    expect(flipkartOffers[0].url).toContain("flipkart.com");
  });

  it("parses Croma, Tata CLiQ (JSON-LD), Reliance Digital, Snapdeal, AJIO, and Myntra HTML", () => {
    const cromaHtml = `
      <li class="product-item">
        <h3 class="product-title">Sony WH-1000XM5</h3>
        <a href="/sony-wh-1000xm5/p/262391">View</a>
        <span class="amount">₹26,990</span>
        <span class="old-price">₹34,990</span>
      </li>`;
    expect(parseCromaSearchHtml(cromaHtml, 5)[0]).toMatchObject({
      storeId: "croma",
      rawPrice: 26990,
      mrp: 34990,
    });

    const tatacliqHtml = `
      <script type="application/ld+json">
      {"@type":"ItemList","itemListElement":[{"item":{"name":"JBL Tune 770NC","url":"/jbl-tune/p-mp001","offers":{"price":5499}}}]}
      </script>`;
    expect(parseTatacliqSearchHtml(tatacliqHtml, 5)[0]).toMatchObject({
      storeId: "tatacliq",
      rawPrice: 5499,
      extractionMethod: "structured_data",
    });

    const relianceHtml = `
      <li class="product-card">
        <p class="sp__name">Apple AirPods Pro 2</p>
        <a href="/apple-airpods-pro/p/493839">View</a>
        <span class="gimCrs">₹21,900</span>
      </li>`;
    expect(parseRelianceDigitalSearchHtml(relianceHtml, 5)[0]).toMatchObject({
      storeId: "reliance_digital",
      rawPrice: 21900,
    });

    const snapdealHtml = `
      <div class="product-tuple-listing">
        <p class="product-title">boAt Bassheads 100</p>
        <a class="dp-widget-link" href="/product/boat-bassheads/12345">Link</a>
        <span class="product-price">Rs. 349</span>
        <span class="product-desc-price">Rs. 999</span>
      </div>`;
    expect(parseSnapdealSearchHtml(snapdealHtml, 5)[0]).toMatchObject({
      storeId: "snapdeal",
      rawPrice: 349,
      mrp: 999,
    });

    const ajioHtml = `<script>window.__PRELOADED_STATE__ = {"grid":{"entities":{"products":{"p1":{"name":"Running Shoes","brandName":"Nike","url":"/nike-shoes/p/4601","price":{"value":2999},"wasPriceData":{"value":4999},"images":[]}}}}};</script>`;
    expect(parseAjioSearchHtml(ajioHtml, 5)[0]).toMatchObject({
      storeId: "ajio",
      rawPrice: 2999,
      mrp: 4999,
    });

    const myntraHtml = `<script>window.__myx = {"searchData":{"results":{"products":[{"productName":"Ultraboost","brand":"Adidas","landingPageUrl":"/shoes/adidas/123/buy","price":7999,"mrp":15999}]}}};</script>`;
    expect(parseMyntraSearchHtml(myntraHtml, 5)[0]).toMatchObject({
      storeId: "myntra",
      rawPrice: 7999,
      mrp: 15999,
    });
  });

  it("validates remote ParserConfig & FeatureFlagsConfig with zod and defaults AJIO/Myntra off", () => {
    expect(DEFAULT_FEATURE_FLAGS.enableAjio).toBe(false);
    expect(DEFAULT_FEATURE_FLAGS.enableMyntra).toBe(false);
    expect(validateParserConfig(DEFAULT_PARSER_CONFIG)).not.toBeNull();
    expect(validateFlagsConfig(DEFAULT_FEATURE_FLAGS)).not.toBeNull();
    expect(validateParserConfig({ bad: true })).toBeNull();
    expect(looksBlocked("<html>Please verify you are human (CAPTCHA)</html>")).toBe(true);
  });
});
