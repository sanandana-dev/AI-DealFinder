import * as cheerio from "cheerio";
import { DEFAULT_RETAILERS } from "../config.js";
import { validateImageUrl } from "../imageUtils.js";
import { parsePrice } from "../priceUtils.js";
import type { RawOffer, RetailerParserConfig } from "../types.js";

const BASE_URL = "https://www.myntra.com";

export function parseMyntraSearchHtml(
  html: string,
  maxResults = 10,
  config: RetailerParserConfig = DEFAULT_RETAILERS.myntra
): RawOffer[] {
  const offers: RawOffer[] = [];

  // 1. window.__myx
  const myxMatch = /window\.__myx\s*=\s*({[\s\S]+?});?\s*<\/script>/i.exec(html);
  if (myxMatch) {
    try {
      const myx = JSON.parse(myxMatch[1]);
      const products = myx?.searchData?.results?.products || [];
      if (Array.isArray(products)) {
        for (const p of products) {
          if (offers.length >= maxResults) break;
          if (!p || typeof p !== "object") continue;
          const pName = String(p.productName || p.product || "").trim();
          const brand = String(p.brand || "").trim();
          const title =
            brand && pName && !pName.toLowerCase().includes(brand.toLowerCase())
              ? `${brand} ${pName}`.trim()
              : pName || brand;
          const landingPage = String(p.landingPageUrl || "").trim();
          if (!title || !landingPage) continue;

          const price = Number(p.price || 0);
          if (!Number.isFinite(price) || price <= 0) continue;
          const mrpRaw = Number(p.mrp || 0);
          const mrp = Number.isFinite(mrpRaw) && mrpRaw > price ? mrpRaw : null;

          let rawImg = p.searchImage || p.image || null;
          if (typeof rawImg === "string") {
            if (rawImg.startsWith("//")) rawImg = "https:" + rawImg;
            else if (rawImg.startsWith("http://")) rawImg = "https://" + rawImg.slice(7);
          }
          const imageUrl = typeof rawImg === "string" && validateImageUrl(rawImg, "myntra") ? rawImg : null;

          offers.push({
            storeId: "myntra",
            storeName: config.storeName,
            sourceTitle: title,
            url: new URL(landingPage, BASE_URL).toString(),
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
      // ignore malformed __myx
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

    const rawUrl = card.find(sel.linkSelectors[0] || "a[href]").first().attr("href") || "";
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
      storeId: "myntra",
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
