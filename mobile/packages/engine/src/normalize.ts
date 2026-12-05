import type { NormalizedSpecs, RawOffer } from "./types.js";

const BLOCKED_URL_PATTERNS = [".example", "localhost", "127.0.0.1", "0.0.0.0", "::1"];

export function isValidProductUrl(url: string | null | undefined): boolean {
  if (!url || !url.startsWith("https://")) return false;
  if (BLOCKED_URL_PATTERNS.some((bad) => url.includes(bad))) return false;
  try {
    const parsed = new URL(url);
    const netloc = parsed.hostname.toLowerCase();
    if (!netloc || !netloc.includes(".")) return false;
    const parts = netloc.split(".");
    if (parts.every((p) => /^\d+$/.test(p))) return false;
    return true;
  } catch {
    return false;
  }
}

const STORAGE_RE = /(\d+(?:\.\d+)?)\s*-?\s*(gb|tb|gigabytes?|terabytes?)\b/i;
const SCREEN_RE = /(\d{1,2}(?:\.\d)?)\s*(?:inch|in\b|")/i;

const COLOR_GROUPS: Record<string, string[]> = {
  black: ["black", "midnight", "phantom black", "space black", "graphite", "jet black", "onyx"],
  white: ["white", "starlight", "pearl white", "ivory", "alpine white"],
  blue: ["blue", "sierra blue", "navy", "midnight blue", "ocean blue"],
  silver: ["silver", "titanium", "natural titanium", "steel"],
  gold: ["gold", "champagne gold"],
  green: ["green", "alpine green", "forest green"],
  red: ["red", "product red"],
  purple: ["purple", "deep purple", "lavender"],
};

const GPU_ALIASES: Record<string, string> = {
  rtx4050: "RTX 4050",
  "rtx 4050": "RTX 4050",
  "geforce rtx 4050": "RTX 4050",
  rtx4060: "RTX 4060",
  "rtx 4060": "RTX 4060",
  "geforce rtx 4060": "RTX 4060",
  rtx4070: "RTX 4070",
  "rtx 4070": "RTX 4070",
  "geforce rtx 4070": "RTX 4070",
  rtx4090: "RTX 4090",
  "rtx 4090": "RTX 4090",
  rtx3050: "RTX 3050",
  "rtx 3050": "RTX 3050",
  gtx1650: "GTX 1650",
  "gtx 1650": "GTX 1650",
};

const INTEGRATED_GPU_PATTERNS = [
  /\bbuilt.in\s+graphics\b/i,
  /\bintegrated\s+graphics\b/i,
  /\bintel\s+(?:uhd|iris|xe|graphics)\b/i,
  /\bamd\s+radeon\s+(?:610m|680m|660m|740m|780m)\b/i,
  /\buhd\s+graphics\b/i,
  /\bintel\s+graphics\b/i,
];

export const KNOWN_BRANDS = new Set([
  "apple", "samsung", "sony", "boat", "jbl", "dell", "hp", "lenovo", "asus",
  "acer", "msi", "oneplus", "xiaomi", "realme", "lg", "google", "nothing",
  "motorola", "vivo", "oppo", "poco", "philips", "noise", "canon", "nikon",
  "logitech", "panasonic", "whirlpool", "bosch", "tcl", "nintendo", "xbox",
  "gopro", "kindle", "portronics", "zebronics", "redragon", "corsair", "razer",
  "keychron", "hyperx", "boult", "mivi", "ambrane", "ptron",
  "prestige", "pigeon", "bajaj", "havells", "crompton", "morphy richards", "kent",
  "nike", "adidas", "puma", "reebok", "under armour", "asics", "new balance",
  "skechers", "woodland", "bata", "crocs", "red tape", "sparx",
  "levis", "levi's", "zara", "h&m", "allen solly", "peter england",
  "van heusen", "louis philippe", "u.s. polo assn.", "us polo", "tommy hilfiger",
  "calvin klein", "roadster", "hrx", "wrogn", "max", "pantaloons", "zudio",
]);

export const PRODUCT_BRAND_HINTS: Record<string, string> = {
  iphone: "apple",
  macbook: "apple",
  ipad: "apple",
  airpods: "apple",
  galaxy: "samsung",
  pixel: "google",
  playstation: "sony",
  bravia: "sony",
  xbox: "microsoft",
  kindle: "amazon",
};

function cleanNumber(n: string): string {
  return n.includes(".") ? n.replace(/0+$/, "").replace(/\.$/, "") : n;
}

function escapeRegExp(str: string): string {
  return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function titlecaseBrand(brand: string): string {
  if (brand === "hp") return "HP";
  return brand.replace(/\b\w/g, (c) => c.toUpperCase());
}

export function extractCpu(text: string): string | null {
  if (!text) return null;
  const mIntel = /\b(?:intel\s+)?(core\s+i[3579](?:-|\s+)\d{4,5}[a-z0-9]*)\b/i.exec(text);
  if (mIntel) {
    return mIntel[1].replace(/core\s+i([3579])[\s-]+/i, "Core i$1-").replace(/\s+/g, " ");
  }
  const mIntelBare = /\b(?:intel\s+)?(i[3579]-\d{4,5}[a-z0-9]*)\b/i.exec(text);
  if (mIntelBare) {
    const raw = mIntelBare[1];
    return `Core ${raw.charAt(0).toUpperCase()}${raw.slice(1)}`;
  }
  const mIntelGen = /\b(?:intel\s+)?(core\s+i[3579])\b/i.exec(text);
  if (mIntelGen) return mIntelGen[1].replace(/\s+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
  const mIntelSeries = /\b(?:intel\s+)?(?:core\s+)?i([3579])\b/i.exec(text);
  if (mIntelSeries) return `Core i${mIntelSeries[1]}`;

  const mAmd = /\b(?:amd\s+)?(ryzen\s+[3579](?:-|\s+)\d{4,5}[a-z0-9]*)\b/i.exec(text);
  if (mAmd) {
    const parts = mAmd[1].split(/[\s-]+/);
    if (parts.length >= 3) return `Ryzen ${parts[1]} ${parts[2].toUpperCase()}`;
    return mAmd[1];
  }
  const mAmdGen = /\b(?:amd\s+)?(ryzen\s+[3579])\b/i.exec(text);
  if (mAmdGen) return mAmdGen[1].replace(/\s+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());

  const mApple = /\b(m[1234](?:\s+(?:pro|max|ultra))?)\b/i.exec(text);
  if (mApple) return mApple[1].toUpperCase();

  const mSnap = /\b(snapdragon\s+(?:8\s+gen\s+\d+|[4678]\s+(?:gen\s+\d+|plus)?|\d{3,4}))\b/i.exec(text);
  if (mSnap) return mSnap[1].replace(/\s+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());

  return null;
}

function stripRamTokens(text: string): string {
  return String(text || "")
    .replace(/\b\d+\s*(?:-|\/)?\s*gb\s*(?:ram|ddr\d*|lpddr\d*|memory)\b/gi, " ")
    .replace(/\b(?:ram|memory)\s*(?:of\s*|:\s*)?\d+\s*(?:-|\/)?\s*gb\b/gi, " ");
}

function stripStorageTokens(text: string): string {
  return String(text || "")
    .replace(/\b\d+(?:\.\d+)?\s*(?:-|\/)?\s*(?:tb|gb)\s*(?:ssd|nvme|pcie|m\.2|hdd|emmc|ufs|rom|storage)\b/gi, " ")
    .replace(/\b\d+(?:\.\d+)?\s*(?:-|\/)?\s*(?:tb|terabytes?)\b/gi, " ");
}

export function normalizeStorage(text: string): string | null {
  const rawStr = String(text || "");
  const lowered = stripRamTokens(rawStr).toLowerCase();

  // Check slash pair e.g. "8GB/128GB" or "16/512GB"
  const pairMatch = /\b(\d{1,2})\s*(?:gb)?\s*\/\s*(\d{2,4})\s*(gb|tb)\b/i.exec(rawStr);
  if (pairMatch) {
    const storNum = Number.parseFloat(pairMatch[2]);
    const unit = pairMatch[3].toUpperCase();
    if (unit === "TB" || storNum >= 64) {
      return `${cleanNumber(pairMatch[2])}${unit}`;
    }
  }

  const ssdMatch =
    /(\d+(?:\.\d+)?)\s*(?:-|\/)?\s*(tb|gb)\s*(?:ssd|nvme|pcie|m\.2)\b|\b(?:ssd|nvme|pcie|m\.2)\s*(?:of\s*|:\s*)?(\d+(?:\.\d+)?)\s*(?:-|\/)?\s*(tb|gb)\b/i.exec(
      lowered
    );
  if (ssdMatch) {
    const vNum = cleanNumber(ssdMatch[1] || ssdMatch[3]);
    const u = (ssdMatch[2] || ssdMatch[4]).toLowerCase();
    return `${vNum}${u.startsWith("t") ? "TB" : "GB"}`;
  }

  const otherMatch =
    /(\d+(?:\.\d+)?)\s*(?:-|\/)?\s*(tb|gb)\s*(?:hdd|emmc|ufs|rom|storage|internal|hard\s*drive|hard\s*disk)\b|\b(?:hdd|emmc|ufs|rom|storage|internal|hard\s*drive|hard\s*disk)\s*(?:of\s*|:\s*)?(\d+(?:\.\d+)?)\s*(?:-|\/)?\s*(tb|gb)\b/i.exec(
      lowered
    );
  if (otherMatch) {
    const vNum = cleanNumber(otherMatch[1] || otherMatch[3]);
    const u = (otherMatch[2] || otherMatch[4]).toLowerCase();
    return `${vNum}${u.startsWith("t") ? "TB" : "GB"}`;
  }

  const tbMatch = /\b(\d+(?:\.\d+)?)\s*(?:-|\/)?\s*(tb|terabytes?)\b/i.exec(lowered);
  if (tbMatch) {
    return `${cleanNumber(tbMatch[1])}TB`;
  }

  for (const m of lowered.matchAll(/\b(\d+(?:\.\d+)?)\s*(?:-|\/)?\s*(gb|gigabytes?)\b/gi)) {
    const val = Number.parseFloat(m[1]);
    if (val >= 64) {
      return `${cleanNumber(m[1])}GB`;
    }
  }

  return null;
}

export function normalizeRam(text: string): string | null {
  const rawStr = String(text || "");
  const lowered = stripStorageTokens(rawStr).toLowerCase();

  const pairMatch = /\b(\d{1,2})\s*(?:gb)?\s*\/\s*(\d{2,4})\s*(?:gb|tb)\b/i.exec(rawStr);
  if (pairMatch) {
    const ramVal = Number.parseInt(pairMatch[1], 10);
    if (ramVal <= 128) return `${ramVal}GB`;
  }

  const mRam =
    /(\d+)\s*(?:-|\/)?\s*gb\s*(?:ram|ddr\d*|lpddr\d*|memory)\b|\b(?:ram|memory)\s*(?:of\s*|:\s*)?(\d+)\s*(?:-|\/)?\s*gb\b|\bram\s+(\d+)\s*(?:-|\/)?\s*gb\b/i.exec(
      lowered
    );
  if (mRam) {
    const val = Number.parseInt(mRam[1] || mRam[2] || mRam[3], 10);
    if (val <= 128) return `${val}GB`;
  }

  for (const m of lowered.matchAll(/\b(\d+)\s*(?:-|\/)?\s*(?:gb|gigabytes?)\b/gi)) {
    const val = Number.parseInt(m[1], 10);
    if ([2, 3, 4, 6, 8, 12, 16, 24, 32, 64].includes(val)) {
      return `${val}GB`;
    }
  }

  return null;
}

export function normalizeScreen(text: string): string | null {
  const m = SCREEN_RE.exec(text);
  return m ? `${m[1]}"` : null;
}

export function normalizeColor(text: string): [string | null, string | null] {
  const lowered = text.toLowerCase();
  for (const [group, aliases] of Object.entries(COLOR_GROUPS)) {
    for (const alias of aliases) {
      const idx = lowered.indexOf(alias);
      if (idx !== -1) {
        const original = text.slice(idx, idx + alias.length);
        return [group, original.replace(/\b\w/g, (c) => c.toUpperCase())];
      }
    }
  }
  return [null, null];
}

export function normalizeGpu(text: string): string | null {
  const lowered = text.toLowerCase();
  for (const [alias, canonical] of Object.entries(GPU_ALIASES)) {
    if (lowered.includes(alias)) return canonical;
  }
  for (const pat of INTEGRATED_GPU_PATTERNS) {
    if (pat.test(lowered)) return "INTEGRATED";
  }
  return null;
}

export function normalizeBrand(text: string, hint?: string | null): string | null {
  const lowered = text.toLowerCase();
  if (hint) {
    const h = hint.trim().toLowerCase();
    if (h === "nothing") {
      if (/\bnothing\s+(?:phone|ear)\b/i.test(lowered)) return titlecaseBrand(h);
    } else if (KNOWN_BRANDS.has(h)) {
      return titlecaseBrand(h);
    }
  }

  const noiseStripped = lowered.replace(
    /\b(?:active\s+|ambient\s+)?noise\s+(?:cancell?ing|cancellation|reduction|isolation)\b/gi,
    ""
  );

  const candidates: Array<[number, number, string]> = [];
  for (const brand of KNOWN_BRANDS) {
    if (brand === "max" && /\b(pro\s+max|air\s+max|max\s+pro)\b/i.test(lowered)) continue;
    if (brand === "nothing" && !/\bnothing\s+(?:phone|ear)\b/i.test(lowered)) continue;
    const target = brand === "noise" ? noiseStripped : lowered;
    const re = new RegExp(`\\b${escapeRegExp(brand)}\\b`, "gi");
    for (const m of target.matchAll(re)) {
      if (m.index !== undefined) {
        candidates.push([m.index, -brand.length, brand]);
      }
    }
  }

  if (candidates.length > 0) {
    candidates.sort((a, b) => (a[0] !== b[0] ? a[0] - b[0] : a[1] - b[1]));
    return titlecaseBrand(candidates[0][2]);
  }

  for (const [hintKey, brand] of Object.entries(PRODUCT_BRAND_HINTS)) {
    if (new RegExp(`\\b${escapeRegExp(hintKey)}\\b`, "i").test(lowered)) {
      return titlecaseBrand(brand);
    }
  }
  return null;
}

export function extractModel(text: string, brand: string | null): string | null {
  let t = text;
  if (brand) {
    t = t.replace(new RegExp(`\\b${escapeRegExp(brand)}\\b`, "gi"), "");
    for (const [hintKey, b] of Object.entries(PRODUCT_BRAND_HINTS)) {
      if (b.toLowerCase() === brand.toLowerCase()) {
        t = t.replace(new RegExp(`\\b${escapeRegExp(hintKey)}\\b`, "gi"), "");
      }
    }
  }
  t = t.replace(new RegExp(STORAGE_RE.source, "gi"), "");
  t = t.replace(/\bram\b/gi, "");
  t = t.replace(/\d+\s*gb\b/gi, "");
  t = t.replace(new RegExp(SCREEN_RE.source, "gi"), "");
  for (const alias of Object.keys(GPU_ALIASES)) {
    t = t.replace(new RegExp(escapeRegExp(alias), "gi"), "");
  }
  t = t.replace(/\bnvidia\b|\bgeforce\b/gi, "");
  t = t.replace(/\bssd\b|\bhdd\b/gi, "");
  for (const aliases of Object.values(COLOR_GROUPS)) {
    for (const alias of aliases) {
      t = t.replace(new RegExp(escapeRegExp(alias), "gi"), "");
    }
  }
  t = t.replace(/[()[\],|/-]/g, " ");
  t = t.replace(/\s+/g, " ").trim().toLowerCase();
  if (!t) return null;
  return t.replace(/\s+/g, "-");
}

export function normalizeGeneration(text: string): string | null {
  const m = /\b(\d{1,2})(?:st|nd|rd|th)?\s*gen(?:eration)?\b|\bgen\s*(\d{1,2})\b/i.exec(text);
  if (!m) return null;
  return `${m[1] || m[2]}th Gen`;
}

export function normalizeBundle(text: string): string | null {
  const m = /\b(combo|bundle|with\s+charger|with\s+case|with\s+adapter|pack\s+of\s+\d+)\b/i.exec(text);
  return m ? m[1].toLowerCase().trim() : null;
}

export function normalizeOfferSpecs(offer: RawOffer, hintBrand?: string | null): NormalizedSpecs {
  const title = offer.sourceTitle || "";
  const brand = normalizeBrand(title, offer.brand ?? hintBrand);
  const [color, colorRaw] = normalizeColor(title);
  const ram = offer.rawSpecs?.ram ? normalizeRam(offer.rawSpecs.ram) ?? offer.rawSpecs.ram : normalizeRam(title);
  const storage = offer.rawSpecs?.storage
    ? normalizeStorage(offer.rawSpecs.storage) ?? offer.rawSpecs.storage
    : normalizeStorage(title);
  const gpu = normalizeGpu(title);
  const cpu = extractCpu(title);
  const screenSize = normalizeScreen(title);
  const generation = normalizeGeneration(title);
  const bundle = normalizeBundle(title);
  const model = extractModel(title, brand);

  const specSources: Record<string, string> = {};
  if (brand) specSources.brand = offer.brand ? "raw_specs" : "title_labeled";
  if (ram) specSources.ram = offer.rawSpecs?.ram ? "raw_specs" : "title_labeled";
  if (storage) specSources.storage = offer.rawSpecs?.storage ? "raw_specs" : "title_labeled";

  return {
    brand,
    model,
    storage,
    ram,
    color,
    colorRaw,
    gpu,
    screenSize,
    cpu,
    generation,
    bundle,
    productType: null,
    specSources,
  };
}
