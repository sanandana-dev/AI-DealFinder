import * as cheerio from "cheerio";
import { DEFAULT_RETAILERS } from "../config.js";
import { validateImageUrl } from "../imageUtils.js";
import { parsePrice } from "../priceUtils.js";
import type { RawOffer, RetailerParserConfig } from "../types.js";

const BASE_URL = "https://www.ajio.com";

export function parseAjioSearchHtml(
  html: string,
  maxResults = 10,
  config: RetailerParserConfig = DEFAULT_RETAILERS.ajio
): RawOffer[] {
  const offers: RawOffer[] = [];

  // 1. Try window.__PRELOADED_STATE__
  const match = /window\.__PRELOADED_STATE__\s*=\s*({[\s\S]+?});?\s*<\/script>/i.exec(html);
  if (match) {
    try {
      const state = JSON.parse(match[1]);
      const entities = state?.grid?.entities;
      const products = entities?.products ?? entities;
      if (products && typeof products === "object") {
        for (const p of Object.values(products) as Record<string, unknown>[]) {
          if (offers.length >= maxResults) break;
          if (!p || typeof p !== "object") continue;
          const pName = typeof p.name === "string" ? p.name : "";
          const brand =
            (p.fnlColorVariantData as Record<string, unknown>)?.brandName ||
            (typeof p.brandName === "string" ? p.brandName : "");
          const title =
            brand && pName && !pName.toLowerCase().includes(String(brand).toLowerCase())
              ? `${brand} ${pName}`.trim()
              : pName || String(brand);
          const urlSlug = typeof p.url === "string" ? p.url : "";
          if (!title || !urlSlug) continue;

          const price = Number((p.price as Record<string, unknown>)?.value || 0);
          if (!Number.isFinite(price) || price <= 0) continue;
          const mrpVal = Number((p.wasPriceData as Record<string, unknown>)?.value || 0);
          const mrp = Number.isFinite(mrpVal) && mrpVal > price ? mrpVal : null;

          const images = Array.isArray(p.images) ? p.images : [];
          const rawImg = images[0] && typeof images[0] === "object" ? (images[0] as Record<string, unknown>).url : null;
          const imageUrl = typeof rawImg === "string" && validateImageUrl(rawImg, "ajio") ? rawImg : null;

          offers.push({
            storeId: "ajio",
            storeName: config.storeName,
            sourceTitle: title,
            url: new URL(urlSlug, BASE_URL).toString(),
            rawPrice: price,
            mrp,
            currency: "INR",
            availability: "in_stock",
            imageUrl,
            extractionMethod: "structured_data",
          });
        }
      }
    } catch {
      // ignore malformed state
    }
  }

  if (offers.length > 0) return offers;

  // 2. CSS Selector Fallback
  const $ = cheerio.load(html);
  const sel = config.selectors;
  $(sel.cardSelectors.join(", ")).each((_, el) => {
    if (offers.length >= maxResults) return false;
    const card = $(el);
    let title = "";
    for (const ts of sel.titleSelectors) {
      const t = card.find(ts).first().text().trim();
      if (t) {
        title = t;
        break;
      }
    }
    if (!title) return;

    let rawUrl = "";
    for (const ls of sel.linkSelectors) {
      const h = card.find(ls).first().attr("href");
      if (h) {
        rawUrl = h;
        break;
      }
    }
    if (!rawUrl) return;

    let price: number | null = null;
    for (const ps of sel.priceSelectors) {
      const p = parsePrice(card.find(ps).first().text().trim());
      if (p !== null && p > 0) {
        price = p;
        break;
      }
    }
    if (price === null) return;

    let mrp: number | null = null;
    for (const ms of sel.mrpSelectors) {
      const m = parsePrice(card.find(ms).first().text().trim());
      if (m !== null && m >= price) {
        mrp = m;
        break;
      }
    }

    offers.push({
      storeId: "ajio",
      storeName: config.storeName,
      sourceTitle: title,
      url: new URL(rawUrl, BASE_URL).toString(),
      rawPrice: price,
      mrp,
      currency: "INR",
      availability: "in_stock",
      imageUrl: null,
      extractionMethod: "css_selector",
    });
  });

  return offers;
}
