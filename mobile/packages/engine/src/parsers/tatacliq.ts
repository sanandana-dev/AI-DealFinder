import * as cheerio from "cheerio";
import { DEFAULT_RETAILERS } from "../config.js";
import { validateImageUrl } from "../imageUtils.js";
import { parsePrice } from "../priceUtils.js";
import type { RawOffer, RetailerParserConfig } from "../types.js";

const BASE_URL = "https://www.tatacliq.com";

export function parseTatacliqSearchHtml(
  html: string,
  maxResults = 5,
  config: RetailerParserConfig = DEFAULT_RETAILERS.tatacliq
): RawOffer[] {
  const $ = cheerio.load(html);
  const offers: RawOffer[] = [];

  // 1. JSON-LD structured data first
  $('script[type="application/ld+json"]').each((_, scriptEl) => {
    if (offers.length >= maxResults) return false;
    try {
      const raw = $(scriptEl).html() || "{}";
      const data = JSON.parse(raw);
      let items: unknown[] = [];
      if (Array.isArray(data)) {
        items = data;
      } else if (data && typeof data === "object") {
        const obj = data as Record<string, unknown>;
        if (obj["@type"] === "ItemList" && Array.isArray(obj.itemListElement)) {
          items = obj.itemListElement;
        } else if (obj["@type"] === "Product") {
          items = [obj];
        }
      }

      for (const item of items) {
        if (offers.length >= maxResults) break;
        if (!item || typeof item !== "object") continue;
        const rec = item as Record<string, unknown>;
        const prod = (rec.item && typeof rec.item === "object" ? rec.item : rec) as Record<string, unknown>;
        const title = typeof prod.name === "string" ? prod.name.trim() : "";
        const url = typeof prod.url === "string" ? prod.url.trim() : "";
        if (!title || !url) continue;

        const offersData = prod.offers;
        let price = 0;
        if (Array.isArray(offersData) && offersData.length > 0 && typeof offersData[0] === "object") {
          price = Number((offersData[0] as Record<string, unknown>).price || 0);
        } else if (offersData && typeof offersData === "object") {
          price = Number((offersData as Record<string, unknown>).price || 0);
        }
        if (!Number.isFinite(price) || price <= 0) continue;

        let imageUrl: string | null = null;
        if (typeof prod.image === "string") imageUrl = prod.image;
        else if (Array.isArray(prod.image) && typeof prod.image[0] === "string") imageUrl = prod.image[0];

        offers.push({
          storeId: "tatacliq",
          storeName: config.storeName,
          sourceTitle: title,
          url: new URL(url, BASE_URL).toString(),
          rawPrice: price,
          mrp: null,
          currency: "INR",
          availability: "in_stock",
          imageUrl: imageUrl && validateImageUrl(imageUrl, "tatacliq") ? imageUrl : null,
          extractionMethod: "structured_data",
        });
      }
    } catch {
      // ignore malformed JSON-LD
    }
  });

  if (offers.length > 0) return offers;

  // 2. CSS Selector Fallback
  const sel = config.selectors;
  let cards = $(sel.cardSelectors.join(", "));
  if (cards.length === 0) cards = $('div:has(> a[href*="/p-"])');

  cards.each((_, el) => {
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

    let imageUrl: string | null = null;
    for (const ims of sel.imageSelectors) {
      const imgEl = card.find(ims).first();
      let rawImg = imgEl.attr("src") || imgEl.attr("data-src");
      if (rawImg) {
        if (!rawImg.startsWith("http")) rawImg = new URL(rawImg, BASE_URL).toString();
        if (validateImageUrl(rawImg, "tatacliq")) {
          imageUrl = rawImg;
          break;
        }
      }
    }

    offers.push({
      storeId: "tatacliq",
      storeName: config.storeName,
      sourceTitle: title,
      url: new URL(rawUrl, BASE_URL).toString(),
      rawPrice: price,
      mrp,
      currency: "INR",
      availability: "in_stock",
      imageUrl,
      extractionMethod: "css_selector",
    });
  });

  return offers;
}
