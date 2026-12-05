import * as cheerio from "cheerio";
import { DEFAULT_RETAILERS } from "../config.js";
import { validateImageUrl } from "../imageUtils.js";
import { parsePrice } from "../priceUtils.js";
import type { RawOffer, RetailerParserConfig } from "../types.js";

const BASE_URL = "https://www.reliancedigital.in";

export function parseRelianceDigitalSearchHtml(
  html: string,
  maxResults = 5,
  config: RetailerParserConfig = DEFAULT_RETAILERS.reliance_digital
): RawOffer[] {
  const $ = cheerio.load(html);
  const offers: RawOffer[] = [];
  const sel = config.selectors;

  let cards = $(sel.cardSelectors.join(", "));
  if (cards.length === 0) {
    cards = $('div:has(> a[href*="/p/"]), li:has(> a[href*="/p/"])');
  }

  cards.each((_, el) => {
    if (offers.length >= maxResults) return false;
    const card = $(el);

    let title = "";
    for (const ts of sel.titleSelectors) {
      const tEl = card.find(ts).first();
      const t = (tEl.attr("title") || tEl.text() || "").trim();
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
    const productUrl = new URL(rawUrl, BASE_URL).toString();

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
        if (validateImageUrl(rawImg, "reliance_digital")) {
          imageUrl = rawImg;
          break;
        }
      }
    }

    const cardText = card.text().toLowerCase();
    const availability = cardText.includes("out of stock") || cardText.includes("sold out") ? "out_of_stock" : "in_stock";

    offers.push({
      storeId: "reliance_digital",
      storeName: config.storeName,
      sourceTitle: title,
      url: productUrl,
      rawPrice: price,
      mrp,
      currency: "INR",
      availability,
      imageUrl,
      extractionMethod: "css_selector",
    });
  });

  return offers;
}
