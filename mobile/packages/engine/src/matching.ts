import { distance } from "fastest-levenshtein";
import type { NormalizedOffer, NormalizedSpecs } from "./types.js";

const STRICT_FIELDS: Array<keyof NormalizedSpecs> = [
  "storage",
  "ram",
  "color",
  "gpu",
  "screenSize",
  "cpu",
  "generation",
  "bundle",
  "productType",
];

const VARIANT_SUFFIX_TOKENS = new Set([
  "pro", "max", "plus", "ultra", "mini", "lite", "fe", "se", "air",
  "neo", "turbo", "gt", "5g", "4g", "+",
]);

const ELECTRONICS_CATEGORIES = new Set([
  "electronics", "laptops", "laptop", "mobiles", "smartphones",
  "smartphone", "smartphones/mobile phones", "tablets", "audio",
  "headphones", "earbuds", "gaming_laptop", "monitors", "tv",
  "television", "smartwatches", "computers", "pc_components",
]);

function ratioFromStrings(a: string, b: string): number {
  if (!a && !b) return 100;
  if (!a || !b) return 0;
  const maxLen = Math.max(a.length, b.length);
  if (maxLen === 0) return 100;
  return ((maxLen - distance(a, b)) / maxLen) * 100;
}

export function tokenSortRatio(a: string, b: string): number {
  const ta = (a.toLowerCase().match(/[a-z0-9+]+/g) || []).sort().join(" ");
  const tb = (b.toLowerCase().match(/[a-z0-9+]+/g) || []).sort().join(" ");
  return ratioFromStrings(ta, tb);
}

export function tokenSetRatio(a: string, b: string): number {
  const setA = new Set(a.toLowerCase().match(/[a-z0-9+]+/g) || []);
  const setB = new Set(b.toLowerCase().match(/[a-z0-9+]+/g) || []);
  const intersection = [...setA].filter((t) => setB.has(t)).sort();
  const diffA = [...setA].filter((t) => !setB.has(t)).sort();
  const diffB = [...setB].filter((t) => !setA.has(t)).sort();

  const sortedInter = intersection.join(" ");
  const combA = [...intersection, ...diffA].join(" ");
  const combB = [...intersection, ...diffB].join(" ");

  return Math.max(
    ratioFromStrings(sortedInter, combA),
    ratioFromStrings(sortedInter, combB),
    ratioFromStrings(combA, combB)
  );
}

export function specsConflict(a: NormalizedSpecs, b: NormalizedSpecs): string | null {
  if (a.brand && b.brand && a.brand.toLowerCase() !== b.brand.toLowerCase()) {
    return `brand mismatch: ${a.brand} vs ${b.brand}`;
  }

  if (a.model && b.model) {
    const tokensA = new Set(a.model.toLowerCase().match(/[a-z0-9+]+/g) || []);
    const tokensB = new Set(b.model.toLowerCase().match(/[a-z0-9+]+/g) || []);

    const suffixDiff: string[] = [];
    for (const t of tokensA) {
      if (!tokensB.has(t) && VARIANT_SUFFIX_TOKENS.has(t)) suffixDiff.push(t);
    }
    for (const t of tokensB) {
      if (!tokensA.has(t) && VARIANT_SUFFIX_TOKENS.has(t)) suffixDiff.push(t);
    }
    if (suffixDiff.length > 0) {
      return `variant suffix mismatch: ${suffixDiff.sort().join(", ")}`;
    }

    const aSubsetB = tokensA.size < tokensB.size && [...tokensA].every((t) => tokensB.has(t));
    const bSubsetA = tokensB.size < tokensA.size && [...tokensB].every((t) => tokensA.has(t));
    if (aSubsetB || bSubsetA) {
      return "model token subset conflict";
    }
  }

  for (const field of STRICT_FIELDS) {
    if (field === "bundle") {
      const aB = (a.bundle || "").toLowerCase().trim();
      const bB = (b.bundle || "").toLowerCase().trim();
      if ((aB || bB) && aB !== bB) {
        return `bundle mismatch: ${a.bundle} vs ${b.bundle}`;
      }
      continue;
    }

    const av = a[field] as string | null;
    const bv = b[field] as string | null;
    if (!av || !bv) continue;

    if (field === "screenSize") {
      const sA = Number.parseFloat(av.replace(/[^\d.]/g, ""));
      const sB = Number.parseFloat(bv.replace(/[^\d.]/g, ""));
      if (Number.isFinite(sA) && Number.isFinite(sB)) {
        if (Math.abs(sA - sB) >= 0.3) return `screen_size mismatch: ${av} vs ${bv}`;
      } else if (av.toLowerCase() !== bv.toLowerCase()) {
        return `screen_size mismatch: ${av} vs ${bv}`;
      }
    } else if (field === "cpu") {
      if (av.toLowerCase().trim() !== bv.toLowerCase().trim()) {
        return `cpu mismatch: ${av} vs ${bv}`;
      }
    } else if (av.toLowerCase() !== bv.toLowerCase()) {
      return `${field} mismatch: ${av} vs ${bv}`;
    }
  }

  return null;
}

export function matchScore(a: NormalizedOffer, b: NormalizedOffer): [number, string] {
  if (a.gtinEan && b.gtinEan && a.gtinEan === b.gtinEan) {
    return [1.0, "deterministic_gtin"];
  }
  if (a.sku && b.sku && a.sku.toLowerCase() === b.sku.toLowerCase() && a.storeId === b.storeId) {
    return [1.0, "deterministic_sku"];
  }

  let sharedKnown = 0;
  for (const f of STRICT_FIELDS) {
    if (a.specs[f] && b.specs[f]) sharedKnown++;
  }

  const titleA = (a.specs.model || a.sourceTitle.toLowerCase()).replace(/-/g, " ");
  const titleB = (b.specs.model || b.sourceTitle.toLowerCase()).replace(/-/g, " ");
  const sortSim = tokenSortRatio(titleA, titleB) / 100.0;
  const setSim = tokenSetRatio(titleA, titleB) / 100.0;
  const sim = Math.max(sortSim, setSim);

  if (
    a.specs.brand &&
    b.specs.brand &&
    a.specs.brand.toLowerCase() === b.specs.brand.toLowerCase() &&
    sharedKnown >= 2 &&
    sim >= 0.85
  ) {
    return [0.95, "exact_attribute_match"];
  }

  if (sim >= 0.88) return [Math.round(sim * 100) / 100, "fuzzy_token_sort"];
  if (sim >= 0.75) return [Math.round(sim * 90) / 100, "fuzzy_borderline"];
  return [0.0, "no_match"];
}

export const MATCH_THRESHOLD = 0.75;

export function groupOffersIntoVariants(
  offers: NormalizedOffer[],
  category?: string | null
): NormalizedOffer[][] {
  const sortedOffers = [...offers].sort((a, b) => {
    const sCmp = (a.storeId || "").localeCompare(b.storeId || "");
    return sCmp !== 0 ? sCmp : (a.url || "").localeCompare(b.url || "");
  });

  const groups: NormalizedOffer[][] = [];
  const isNonElectronics = Boolean(category && !ELECTRONICS_CATEGORIES.has(category.toLowerCase()));

  for (const offer of sortedOffers) {
    let placed = false;
    for (const group of groups) {
      let conflictFound = false;
      let bestConf = 0.0;
      let bestMethod = "no_match";

      for (const member of group) {
        if (specsConflict(offer.specs, member.specs)) {
          conflictFound = true;
          break;
        }
        if (isNonElectronics) {
          const gtinMatch = Boolean(offer.gtinEan && member.gtinEan && offer.gtinEan === member.gtinEan);
          const skuMatch = Boolean(
            offer.sku && member.sku && offer.sku.toLowerCase() === member.sku.toLowerCase() && offer.storeId === member.storeId
          );
          const titleMatch =
            offer.sourceTitle.toLowerCase().trim().replace(/\s+/g, " ") ===
            member.sourceTitle.toLowerCase().trim().replace(/\s+/g, " ");
          if (gtinMatch || skuMatch || titleMatch) {
            bestConf = 1.0;
            bestMethod = gtinMatch ? "deterministic_gtin" : skuMatch ? "deterministic_sku" : "exact_title_equality";
          } else {
            conflictFound = true;
            break;
          }
          continue;
        }

        const [conf, method] = matchScore(offer, member);
        if (conf >= bestConf) {
          bestConf = conf;
          bestMethod = method;
        }
      }

      if (conflictFound) continue;
      if (bestConf >= MATCH_THRESHOLD) {
        offer.matchConfidence = bestConf;
        offer.matchMethod = bestMethod;
        group.push(offer);
        placed = true;
        break;
      }
    }

    if (!placed) {
      offer.matchConfidence = 1.0;
      offer.matchMethod = "new_variant";
      groups.push([offer]);
    }
  }

  return groups;
}

export function canonicalTitle(specs: NormalizedSpecs, fallback: string): string {
  const parts: string[] = [];
  if (specs.brand) parts.push(specs.brand);
  if (specs.model) {
    parts.push(
      specs.model
        .replace(/-/g, " ")
        .replace(/\b\w/g, (c) => c.toUpperCase())
    );
  }
  const detail: string[] = [];
  if (specs.cpu) detail.push(specs.cpu);
  if (specs.storage) detail.push(specs.storage);
  if (specs.ram) detail.push(`${specs.ram} RAM`);
  if (specs.colorRaw) detail.push(specs.colorRaw);
  else if (specs.color) detail.push(specs.color.replace(/\b\w/g, (c) => c.toUpperCase()));
  if (specs.gpu) detail.push(specs.gpu);
  if (specs.screenSize) detail.push(specs.screenSize);

  let title = parts.length > 0 ? parts.join(" ") : fallback;
  if (detail.length > 0) title += ` (${detail.join(", ")})`;
  return title;
}
