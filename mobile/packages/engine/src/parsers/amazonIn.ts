import * as cheerio from "cheerio";
import { DEFAULT_RETAILERS } from "../config.js";
import { validateImageUrl } from "../imageUtils.js";
import { parsePrice } from "../priceUtils.js";
import type { RawOffer, RetailerParserConfig } from "../types.js";

const BASE_URL = "https://www.amazon.in";
const ASIN_IN_PATH = /\/dp\/([A-Z0-9]{10})/;

function cleanAmazonUrl(rawHref: string, asin: string | null): string {
  if (asin) return `${BASE_URL}/dp/${asin}`;
  try {
    const resolved = new URL(rawHref, BASE_URL);
    const m = ASIN_IN_PATH.exec(resolved.pathname);
    if (m) return `${BASE_URL}/dp/${m[1]}`;
    return `${resolved.origin}${resolved.pathname}`;
  } catch {
    return rawHref;
  }
}

export function parseAmazonSearchHtml(
  html: string,
  maxResults = 5,
  config: RetailerParserConfig = DEFAULT_RETAILERS.amazon_in
): RawOffer[] {
  const $ = cheerio.load(html);
  const offers: RawOffer[] = [];
  const sel = config.selectors;

  $(sel.cardSelectors.join(", ")).each((_, el) => {
    if (offers.length >= maxResults) return false;
    const card = $(el);

    let title = "";
    for (const ts of sel.titleSelectors) {
      const candidate = card.find(ts).first().text().trim();
      if (candidate) {
        title = candidate;
        break;
      }
    }
    if (title.length < 15) {
      card.find("div.s-title-instructions-style a, [data-cy='title-recipe'] a").each((_, a) => {
        const altTxt = $(a).text().replace(/\s+/g, " ").trim();
        if (altTxt.length > title.length && !altTxt.toLowerCase().includes("stars") && !altTxt.includes("₹")) {
          title = altTxt;
        }
      });
    }
    if (!title) return;

    let rawHref = "";
    for (const ls of sel.linkSelectors) {
      const href = card.find(ls).first().attr("href");
      if (href) {
        rawHref = href;
        break;
      }
    }
    if (!rawHref) return;

    const asin = card.attr("data-asin") || null;
    const url = cleanAmazonUrl(rawHref, asin);
    if (!url.includes("amazon.in")) return;

    let priceText = "";
    for (const ps of sel.priceSelectors) {
      const txt = card.find(ps).first().text().trim();
      if (txt) {
        priceText = txt;
        break;
      }
    }
    if (!priceText) {
      card.find("span.a-price > span.a-offscreen").each((_, pEl) => {
        const parent = $(pEl).parent();
        if (!parent.hasClass("a-text-price")) {
          priceText = $(pEl).text().trim();
          return false;
        }
      });
    }
    const price = parsePrice(priceText);
    if (price === null) return;

    let mrpText = "";
    for (const ms of sel.mrpSelectors) {
      const txt = card.find(ms).first().text().trim();
      if (txt) {
        mrpText = txt;
        break;
      }
    }
    let mrp = parsePrice(mrpText);
    if (mrp !== null && mrp < price) mrp = null;

    let imageUrl: string | null = null;
    for (const ims of sel.imageSelectors) {
      const rawImg = card.find(ims).first().attr("src");
      if (rawImg && validateImageUrl(rawImg, "amazon_in")) {
        imageUrl = rawImg;
        break;
      }
    }

    let rating: number | null = null;
    const ratingTxt = card.find("span.a-icon-alt").first().text().trim();
    if (ratingTxt) {
      const parsed = Number.parseFloat(ratingTxt.split(" ")[0]);
      if (Number.isFinite(parsed)) rating = parsed;
    }

    let reviewCount: number | null = null;
    const reviewTxt = card
      .find("span.a-size-base.s-underline-text, [data-csa-c-slot-id='ratings-count'] span, a[href*='#customerReviews'] span")
      .first()
      .text()
      .trim();
    if (reviewTxt) {
      const digits = reviewTxt.replace(/[^\d]/g, "");
      if (digits) reviewCount = Number.parseInt(digits, 10);
    }

    const cardTextLower = card.text().toLowerCase();
    const availability = cardTextLower.includes("currently unavailable") ? "out_of_stock" : "in_stock";

    offers.push({
      storeId: "amazon_in",
      storeName: config.storeName,
      sourceTitle: title,
      url,
      rawPrice: price,
      mrp,
      currency: "INR",
      availability,
      rating,
      reviewCount,
      sku: asin,
      imageUrl,
      extractionMethod: "css_selector",
    });
  });

  return offers;
}
