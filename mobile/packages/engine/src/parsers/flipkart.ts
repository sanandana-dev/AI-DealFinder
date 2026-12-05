import * as cheerio from "cheerio";
import type { AnyNode } from "domhandler";
import { DEFAULT_RETAILERS } from "../config.js";
import { validateImageUrl } from "../imageUtils.js";
import { parsePrice } from "../priceUtils.js";
import type { RawOffer, RetailerParserConfig } from "../types.js";

const BASE_URL = "https://www.flipkart.com";
const PRICE_PATTERN = /₹\s?[\d,]+/g;

function isProductUrl(href: string): boolean {
  if (!href) return false;
  try {
    const u = new URL(href, BASE_URL);
    return u.pathname.includes("/p/");
  } catch {
    return href.includes("/p/");
  }
}

function findCardRoot($: cheerio.CheerioAPI, anchor: cheerio.Cheerio<AnyNode>): cheerio.Cheerio<AnyNode> {
  const anchorLen = anchor.text().trim().length;
  if (anchorLen >= 20 && anchorLen <= 1200) return anchor;

  let node = anchor;
  for (let i = 0; i < 8; i++) {
    const parent = node.parent();
    if (!parent || parent.length === 0) break;
    node = parent;
    const len = node.text().trim().length;
    if (len >= 20 && len <= 1200) return node;
  }
  return anchor.parent().length ? anchor.parent() : anchor;
}

function extractTitle(
  $: cheerio.CheerioAPI,
  anchor: cheerio.Cheerio<AnyNode>,
  card: cheerio.Cheerio<AnyNode>,
  titleSelectors: string[]
): string | null {
  for (const sel of titleSelectors) {
    const txt = card.find(sel).first().text().trim();
    if (txt && txt.length > 5 && !txt.toLowerCase().includes("compare")) return txt;
  }

  let imgAlt: string | null = null;
  card.find("img").each((_, img) => {
    const t = ($(img).attr("alt") || "").trim();
    if (t.length > 5 && !["logo", "flipkart", "assured", "badge"].some((k) => t.toLowerCase().includes(k))) {
      imgAlt = t;
      return false;
    }
  });
  if (imgAlt) return imgAlt;

  const anchorTitle = anchor.attr("title");
  if (anchorTitle && anchorTitle.length > 5 && !anchorTitle.toLowerCase().includes("compare")) {
    return anchorTitle.trim();
  }

  let cleaned = anchor
    .text()
    .replace(/\s+/g, " ")
    .trim()
    .replace(/^(?:currently unavailable\s*)?(?:add to compare\s*)?/i, "")
    .trim();
  cleaned = cleaned.split(/\d+\.?\d*\s*\d*[\d,]*\s*ratings?|\d+\s*reviews?|₹/i)[0].trim();
  return cleaned.length > 5 ? cleaned : null;
}

export function parseFlipkartSearchHtml(
  html: string,
  maxResults = 5,
  config: RetailerParserConfig = DEFAULT_RETAILERS.flipkart
): RawOffer[] {
  const $ = cheerio.load(html);
  const offers: RawOffer[] = [];
  const seenUrls = new Set<string>();

  $('a[href*="/p/"]').each((_, el) => {
    if (offers.length >= maxResults) return false;
    const anchor = $(el);
    const href = anchor.attr("href") || "";
    if (!isProductUrl(href)) return;

    let cleanUrl: string;
    try {
      const resolved = new URL(href.split("?")[0], BASE_URL);
      cleanUrl = resolved.toString();
    } catch {
      return;
    }
    if (seenUrls.has(cleanUrl)) return;

    const card = findCardRoot($, anchor);
    const cardText = card.text().replace(/\s+/g, " ").trim();
    const prices = cardText.match(PRICE_PATTERN) || [];
    if (prices.length === 0) return;

    const price = parsePrice(prices[0]);
    if (price === null) return;
    let mrp = prices.length > 1 ? parsePrice(prices[1]) : null;
    if (mrp !== null && mrp < price) mrp = null;

    const title = extractTitle($, anchor, card, config.selectors.titleSelectors);
    if (!title) return;

    let imageUrl: string | null = null;
    card.find("img").each((_, imgEl) => {
      const img = $(imgEl);
      const cands: string[] = [];
      const srcset = img.attr("srcset");
      if (srcset) {
        const parts = srcset
          .split(",")
          .map((p) => p.trim().split(" ")[0])
          .filter(Boolean);
        if (parts.length > 0) cands.push(parts[parts.length - 1]);
      }
      const src = img.attr("src");
      if (src) cands.push(src);
      const dataSrc = img.attr("data-src");
      if (dataSrc) cands.push(dataSrc);

      for (let cand of cands) {
        cand = cand.trim();
        if (cand.startsWith("//")) cand = "https:" + cand;
        if (validateImageUrl(cand, "flipkart")) {
          imageUrl = cand;
          return false;
        }
      }
    });

    const availability = cardText.toLowerCase().includes("sold out") ? "out_of_stock" : "in_stock";
    seenUrls.add(cleanUrl);

    offers.push({
      storeId: "flipkart",
      storeName: config.storeName,
      sourceTitle: title,
      url: cleanUrl,
      rawPrice: price,
      mrp,
      currency: "INR",
      availability,
      imageUrl,
      extractionMethod: "fallback_text",
    });
  });

  return offers;
}
