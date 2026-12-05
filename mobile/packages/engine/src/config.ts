import { z } from "zod";
import type { FeatureFlagsConfig, ParserConfig, RetailerParserConfig } from "./types.js";

export const FetchStrategySchema = z.enum([
  "native",
  "webview",
  "native_then_webview",
  "linkout_only",
]);

export const RetailerParserSelectorsSchema = z.object({
  cardSelectors: z.array(z.string().min(1)).min(1),
  titleSelectors: z.array(z.string().min(1)).min(1),
  linkSelectors: z.array(z.string().min(1)).min(1),
  priceSelectors: z.array(z.string().min(1)).min(1),
  mrpSelectors: z.array(z.string().min(1)),
  imageSelectors: z.array(z.string().min(1)),
});

export const RetailerParserConfigSchema = z.object({
  storeId: z.string().min(1),
  storeName: z.string().min(1),
  baseUrl: z.string().url(),
  searchUrlTemplate: z.string().includes("{q}"),
  strategy: FetchStrategySchema,
  priority: z.number().int().min(1).max(100),
  enabledByDefault: z.boolean(),
  settleDelayMs: z.number().int().min(0).max(10000),
  readySelector: z.string().optional(),
  selectors: RetailerParserSelectorsSchema,
});

export const ParserConfigSchema = z.object({
  schemaVersion: z.number().int().min(1),
  minAppVersion: z.string().min(1),
  updatedAt: z.string().min(1),
  retailers: z.record(z.string(), RetailerParserConfigSchema),
});

export const FeatureFlagsConfigSchema = z.object({
  schemaVersion: z.number().int().min(1),
  minAppVersion: z.string().min(1),
  enableAjio: z.boolean(),
  enableMyntra: z.boolean(),
  dailyRequestBudget: z.number().int().min(10).max(1000),
});

export const DEFAULT_RETAILERS: Record<string, RetailerParserConfig> = {
  amazon_in: {
    storeId: "amazon_in",
    storeName: "Amazon.in",
    baseUrl: "https://www.amazon.in",
    searchUrlTemplate: "https://www.amazon.in/s?k={q}",
    strategy: "webview",
    priority: 1,
    enabledByDefault: true,
    settleDelayMs: 1500,
    readySelector: 'div[data-component-type="s-search-result"]',
    selectors: {
      cardSelectors: ['div[data-component-type="s-search-result"]'],
      titleSelectors: [
        "div.s-title-instructions-style h2 a span",
        "div.s-title-instructions-style a span",
        "[data-cy='title-recipe'] h2 a span",
        "h2 a span",
        "h2 span",
        "h2 a",
        "h2",
      ],
      linkSelectors: ["h2 a", "a.a-link-normal[href*='/dp/']"],
      priceSelectors: ["span.a-price:not(.a-text-price) > span.a-offscreen"],
      mrpSelectors: ["span.a-price.a-text-price > span.a-offscreen"],
      imageSelectors: ["img.s-image", "img[src*='media-amazon']"],
    },
  },
  flipkart: {
    storeId: "flipkart",
    storeName: "Flipkart",
    baseUrl: "https://www.flipkart.com",
    searchUrlTemplate: "https://www.flipkart.com/search?q={q}",
    strategy: "webview",
    priority: 2,
    enabledByDefault: true,
    settleDelayMs: 1500,
    readySelector: 'a[href*="/p/"]',
    selectors: {
      cardSelectors: ['a[href*="/p/"]'],
      titleSelectors: ["div.KzDlHZ", "div._4rR01T", "div.tUxRFH", "a.wjcEIp", "div[class*='title']"],
      linkSelectors: ['a[href*="/p/"]'],
      priceSelectors: ["div.Nx9bqj", "div._30jeq3"],
      mrpSelectors: ["div.yRaY8j", "div._3I9_wc"],
      imageSelectors: ["img"],
    },
  },
  croma: {
    storeId: "croma",
    storeName: "Croma",
    baseUrl: "https://www.croma.com",
    searchUrlTemplate: "https://www.croma.com/searchB?q={q}%3Arelevance",
    strategy: "native_then_webview",
    priority: 3,
    enabledByDefault: true,
    settleDelayMs: 1500,
    selectors: {
      cardSelectors: [
        "li.product-item",
        "div.product-item",
        "div.cp-product",
        "div.product-card",
        "ul.product-list > li",
        "div[data-testid='product-card']",
        "div.plp-card",
      ],
      titleSelectors: ["h3.product-title", "h3", "h2.product-title", "h2", "a.product-title", ".product-info a"],
      linkSelectors: ["a[href*='/p/']", "a[href]"],
      priceSelectors: ["span.amount", "span.new-price", ".plp-srp-new-price", "[data-testid='new-price']", "span.price"],
      mrpSelectors: ["span.old-price", "span.mrp", ".plp-srp-old-price", "span.strike", "del"],
      imageSelectors: ["img[src*='croma']", "picture img", "img[src]", "img[data-src]"],
    },
  },
  tatacliq: {
    storeId: "tatacliq",
    storeName: "Tata CLiQ",
    baseUrl: "https://www.tatacliq.com",
    searchUrlTemplate: "https://www.tatacliq.com/search/?searchCategory=all&text={q}",
    strategy: "native_then_webview",
    priority: 4,
    enabledByDefault: true,
    settleDelayMs: 1500,
    selectors: {
      cardSelectors: [
        "div.ProductModule__base",
        "div.Grid__element",
        "div.ProductDescription__content",
        "div[class*='ProductCard']",
        "div[class*='productCard']",
      ],
      titleSelectors: ["h2", "h3", "div.ProductDescription__title", "[class*='title']"],
      linkSelectors: ["a[href*='/p-']", "a[href]"],
      priceSelectors: ["h3.ProductDescription__price", "[class*='price']", "span.amount"],
      mrpSelectors: ["[class*='actualPrice']", "del"],
      imageSelectors: [".ProductImage__image", "img[src*='tatacliq']", "img[src]", "img[data-src]"],
    },
  },
  reliance_digital: {
    storeId: "reliance_digital",
    storeName: "Reliance Digital",
    baseUrl: "https://www.reliancedigital.in",
    searchUrlTemplate: "https://www.reliancedigital.in/search?q={q}:relevance",
    strategy: "native_then_webview",
    priority: 5,
    enabledByDefault: true,
    settleDelayMs: 1500,
    selectors: {
      cardSelectors: [
        "li.product-card",
        "div.sp__product",
        "div.plp__container li",
        "div[data-testid='sp-product']",
        "div.sp__container",
        "div.product-card",
      ],
      titleSelectors: ["p.sp__name", "div.sp__name", "h2", "h3", ".product-title", "a[title]"],
      linkSelectors: ["a[href*='/p/']", "a[href]"],
      priceSelectors: ["span.gimCrs", "span.sp__price", "span.amount", "span.TextWeb__Text-sc-1cyx778-0", "span.price"],
      mrpSelectors: ["span.mrp", "span.strike", "span.old-price", "del"],
      imageSelectors: [".pdp__main-image img", "img[src*='reliancedigital']", "img[src]", "img[data-src]"],
    },
  },
  snapdeal: {
    storeId: "snapdeal",
    storeName: "Snapdeal",
    baseUrl: "https://www.snapdeal.com",
    searchUrlTemplate: "https://www.snapdeal.com/search?keyword={q}",
    strategy: "native",
    priority: 6,
    enabledByDefault: true,
    settleDelayMs: 1200,
    selectors: {
      cardSelectors: [
        "div.product-tuple-listing",
        "div.favDp",
        "div.product-tuple-description",
        "div[data-js-pos]",
        "div.product-card",
      ],
      titleSelectors: ["p.product-title", "p[title]", ".product-title", "h2", "h3"],
      linkSelectors: ["a.dp-widget-link", "a[href*='/product/']", "a[href]"],
      priceSelectors: ["span.product-price", "span.lfloat.product-price", "span.amount", "span.price"],
      mrpSelectors: ["span.product-desc-price", "span.strike", "del"],
      imageSelectors: ["img.product-image", "picture img", "img[src*='sdlcdn']", "img[lazysrc]"],
    },
  },
  ajio: {
    storeId: "ajio",
    storeName: "AJIO",
    baseUrl: "https://www.ajio.com",
    searchUrlTemplate: "https://www.ajio.com/search/?text={q}",
    strategy: "webview",
    priority: 7,
    enabledByDefault: false,
    settleDelayMs: 1800,
    selectors: {
      cardSelectors: ["div.item", "div.rilrtl-products-list__item", "div[class*='product']"],
      titleSelectors: ["div.nameCls", "div.brand", "a[title]"],
      linkSelectors: ["a[href*='/p/']", "a[href]"],
      priceSelectors: ["span.price", "strong.price"],
      mrpSelectors: ["span.orginal-price", "span.strike"],
      imageSelectors: ["img.rilrtl-lazy-img", "img[src]"],
    },
  },
  myntra: {
    storeId: "myntra",
    storeName: "Myntra",
    baseUrl: "https://www.myntra.com",
    searchUrlTemplate: "https://www.myntra.com/{q}",
    strategy: "webview",
    priority: 8,
    enabledByDefault: false,
    settleDelayMs: 1800,
    selectors: {
      cardSelectors: ["li.product-base"],
      titleSelectors: ["h4.product-product", "h3.product-brand"],
      linkSelectors: ["a[href]"],
      priceSelectors: ["span.product-discountedPrice", "div.product-price span"],
      mrpSelectors: ["span.product-strike"],
      imageSelectors: ["img.img-responsive", "img[src]"],
    },
  },
};

export const DEFAULT_PARSER_CONFIG: ParserConfig = {
  schemaVersion: 1,
  minAppVersion: "1.0.0",
  updatedAt: "2026-11-29T00:00:00Z",
  retailers: DEFAULT_RETAILERS,
};

export const DEFAULT_FEATURE_FLAGS: FeatureFlagsConfig = {
  schemaVersion: 1,
  minAppVersion: "1.0.0",
  enableAjio: false,
  enableMyntra: false,
  dailyRequestBudget: 150,
};

export function validateParserConfig(input: unknown): ParserConfig | null {
  const res = ParserConfigSchema.safeParse(input);
  return res.success ? res.data : null;
}

export function validateFlagsConfig(input: unknown): FeatureFlagsConfig | null {
  const res = FeatureFlagsConfigSchema.safeParse(input);
  return res.success ? res.data : null;
}
