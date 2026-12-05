import { normalizeBrand, normalizeGpu, normalizeRam, normalizeStorage } from "./normalize.js";
import type { ParsedIntent } from "./types.js";

function parseIndianNumber(numStr: string, suffix?: string): number {
  const val = Number.parseFloat(numStr.replace(/,/g, ""));
  if (!Number.isFinite(val)) return 0;
  const s = (suffix || "").toLowerCase();
  if (s === "k") return val * 1000;
  if (s.startsWith("l")) return val * 100000;
  return val;
}

const CATEGORY_KEYWORDS: Array<[string, RegExp]> = [
  ["smartphones", /\b(iphone|smartphone|mobile|phone|galaxy\s+s\d+|oneplus|pixel|redmi|poco|realme|vivo|oppo)\b/i],
  ["laptops", /\b(laptop|macbook|notebook|ultrabook|thinkpad|ideapad|vivobook|zenbook|victus|rog|omen)\b/i],
  ["audio", /\b(earbuds|airpods|headphone|headphones|earphone|speaker|soundbar|tws|neckband|rockerz)\b/i],
  ["tv", /\b(tv|television|oled|qled|4k\s+tv|smart\s+tv|bravia)\b/i],
  ["tablets", /\b(ipad|tablet|tab)\b/i],
  ["smartwatches", /\b(smartwatch|watch|fitbit|garmin|amazfit)\b/i],
  ["fashion", /\b(shoes|sneakers|t-shirt|shirt|jeans|jacket|kurta|dress|hoodie)\b/i],
];

export function parseQuery(rawQuery: string): ParsedIntent {
  const raw = (rawQuery || "").trim();
  let working = raw;

  let minPrice: number | null = null;
  let maxPrice: number | null = null;

  // Range: "20k to 40k", "20000-40000", "between 15000 and 30000"
  const rangeMatch =
    /\b(?:between\s+)?(?:₹|rs\.?|inr)?\s*(\d+(?:,\d+)*(?:\.\d+)?)\s*(k|lac|lakh|lakhs)?\s*(?:-|to|and)\s*(?:₹|rs\.?|inr)?\s*(\d+(?:,\d+)*(?:\.\d+)?)\s*(k|lac|lakh|lakhs)?\b/i.exec(
      working
    );
  if (rangeMatch) {
    minPrice = parseIndianNumber(rangeMatch[1], rangeMatch[2]);
    maxPrice = parseIndianNumber(rangeMatch[3], rangeMatch[4]);
    working = working.replace(rangeMatch[0], " ");
  } else {
    // Upper bound: "under 60k", "below 50000", "upto 25k", "less than ₹30,000"
    const underMatch =
      /\b(?:under|below|upto|up\s+to|less\s+than|max|budget)\s*(?:₹|rs\.?|inr)?\s*(\d+(?:,\d+)*(?:\.\d+)?)\s*(k|lac|lakh|lakhs)?\b/i.exec(
        working
      );
    if (underMatch) {
      maxPrice = parseIndianNumber(underMatch[1], underMatch[2]);
      working = working.replace(underMatch[0], " ");
    }

    // Lower bound: "above 20k", "over 15000"
    const aboveMatch =
      /\b(?:above|over|more\s+than|min)\s*(?:₹|rs\.?|inr)?\s*(\d+(?:,\d+)*(?:\.\d+)?)\s*(k|lac|lakh|lakhs)?\b/i.exec(
        working
      );
    if (aboveMatch) {
      minPrice = parseIndianNumber(aboveMatch[1], aboveMatch[2]);
      working = working.replace(aboveMatch[0], " ");
    }
  }

  const brand = normalizeBrand(raw);
  const storage = normalizeStorage(raw);
  const ram = normalizeRam(raw);
  const gpu = normalizeGpu(raw);

  const requiredSpecs: Record<string, string> = {};
  if (storage) requiredSpecs.storage = storage;
  if (ram) requiredSpecs.ram = ram;
  if (gpu) requiredSpecs.gpu = gpu;
  if (/\b5g\b/i.test(raw)) requiredSpecs.connectivity = "5G";

  let category: string | null = null;
  for (const [cat, re] of CATEGORY_KEYWORDS) {
    if (re.test(raw)) {
      category = cat;
      break;
    }
  }

  const cleanQuery = working
    .replace(/\b(?:best|top|cheap|affordable|good|for|with|in|india)\b/gi, " ")
    .replace(/\s+/g, " ")
    .trim();

  return {
    rawQuery: raw,
    cleanQuery: cleanQuery || raw,
    category,
    subcategory: null,
    brand,
    minPrice,
    maxPrice,
    requiredSpecs,
    requestedProductType: null,
    useCase: /\bgaming\b/i.test(raw) ? "gaming" : null,
  };
}
