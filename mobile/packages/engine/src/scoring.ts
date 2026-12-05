import type {
  ConfidenceBreakdown,
  DealScoreOutput,
  DealVerdict,
  ExtractionMethod,
  FakeDiscountFlag,
  HistoryStats,
  NormalizedOffer,
} from "./types.js";

export function computeDiscountPct(original: number, current: number): number {
  if (original <= 0) return 0.0;
  return Math.round(((original - current) / original) * 1000) / 10;
}

export function discountTier(pct: number | null | undefined): string | null {
  if (pct === null || pct === undefined) return null;
  if (pct >= 99.0) return "99+";
  if (pct >= 95.0) return "95-98";
  if (pct >= 90.0) return "90-94";
  if (pct >= 80.0) return "80-89";
  if (pct >= 70.0) return "70-79";
  if (pct >= 65.0) return "65-69";
  return null;
}

export function computeVerifiedDiscount(
  currentPrice: number,
  history: HistoryStats
): [number | null, string] {
  if (!history.sufficient) {
    return [null, "insufficient price history"];
  }

  if (history.median90d !== null && history.median90d > 0) {
    if (currentPrice < history.median90d) {
      return [
        computeDiscountPct(history.median90d, currentPrice),
        `vs. 90-day median (₹${Math.round(history.median90d).toLocaleString("en-IN")})`,
      ];
    }
    return [0.0, `at or above 90-day median (₹${Math.round(history.median90d).toLocaleString("en-IN")})`];
  }

  if (history.low90d !== null && currentPrice < history.low90d) {
    const pct = computeDiscountPct(history.low90d, currentPrice);
    return [pct, `${pct.toFixed(0)}% below 90-day low (₹${Math.round(history.low90d).toLocaleString("en-IN")})`];
  }

  if (history.avg30d !== null) {
    if (currentPrice < history.avg30d) {
      return [
        computeDiscountPct(history.avg30d, currentPrice),
        `vs. 30-day average (₹${Math.round(history.avg30d).toLocaleString("en-IN")})`,
      ];
    }
    return [0.0, `above 30-day average (₹${Math.round(history.avg30d).toLocaleString("en-IN")})`];
  }

  return [null, "insufficient price history"];
}

export function detectFakeDiscount(
  currentPrice: number,
  mrp: number | null | undefined,
  history: HistoryStats
): FakeDiscountFlag {
  if (!mrp || mrp <= currentPrice) {
    return {
      isFakeDiscount: false,
      advertisedDiscountPct: 0.0,
      realDiscountVs30dPct: null,
      warningMessage: null,
    };
  }

  const advertisedPct = computeDiscountPct(mrp, currentPrice);
  if (!history.sufficient || history.avg30d === null) {
    return {
      isFakeDiscount: false,
      advertisedDiscountPct: advertisedPct,
      realDiscountVs30dPct: null,
      warningMessage: "Not enough price history yet to verify whether this discount is genuine.",
    };
  }

  const realPct = computeDiscountPct(history.avg30d, currentPrice);
  let isFake = false;
  let warning: string | null = null;

  if (advertisedPct >= 20.0 && currentPrice > history.avg30d) {
    isFake = true;
    const diff = Math.round(currentPrice - history.avg30d);
    warning = `Advertised as ${advertisedPct.toFixed(0)}% off MRP (₹${Math.round(mrp).toLocaleString("en-IN")}), but the current price is ₹${diff.toLocaleString("en-IN")} higher than the 30-day average of ₹${Math.round(history.avg30d).toLocaleString("en-IN")}.`;
  } else if (history.high90d && currentPrice >= history.high90d * 0.98 && advertisedPct > 15.0) {
    isFake = true;
    warning = `This price is near its 90-day high (₹${Math.round(history.high90d).toLocaleString("en-IN")}) despite the advertised discount.`;
  }

  return {
    isFakeDiscount: isFake,
    advertisedDiscountPct: advertisedPct,
    realDiscountVs30dPct: realPct,
    warningMessage: warning,
  };
}

const EXTRACTION_WEIGHT: Record<ExtractionMethod, number> = {
  structured_data: 1.0,
  css_selector: 0.92,
  fallback_text: 0.75,
};

export function freshnessWeight(checkedAt: Date, now: Date = new Date()): number {
  const ageMs = now.getTime() - checkedAt.getTime();
  if (ageMs <= 15 * 60 * 1000) return 1.0;
  if (ageMs <= 2 * 60 * 60 * 1000) return 0.95;
  if (ageMs <= 12 * 60 * 60 * 1000) return 0.8;
  if (ageMs <= 24 * 60 * 60 * 1000) return 0.6;
  return 0.4;
}

export function computeConfidence(offer: NormalizedOffer, sourceStatusOk = true): ConfidenceBreakdown {
  const f = freshnessWeight(offer.checkedAt);
  const e = EXTRACTION_WEIGHT[offer.extractionMethod] ?? 0.8;
  const m = Math.max(offer.matchConfidence || 0.5, 0.5);
  const s = sourceStatusOk ? 1.0 : 0.85;
  const overall = Math.round(f * e * m * s * 1000) / 1000;
  return {
    freshnessWeight: f,
    extractionWeight: e,
    matchWeight: m,
    sourceStatusWeight: s,
    overall,
  };
}

export function computeDealScore(
  offer: NormalizedOffer,
  history: HistoryStats,
  competitorPrices: number[] = []
): DealScoreOutput {
  const fakeDiscount = detectFakeDiscount(offer.finalPrice, offer.mrp, history);
  const [verifiedDiscountPct, verifiedDiscountBasis] = computeVerifiedDiscount(offer.finalPrice, history);
  const confidence = computeConfidence(offer, true);

  const has90dData =
    history.sufficient &&
    history.daysOfData >= 14 &&
    (history.observationCount === undefined || history.observationCount >= 5) &&
    history.low90d !== null &&
    history.high90d !== null;

  if (!has90dData) {
    // Verdict capped at INSUFFICIENT_DATA without longitudinal history
    return {
      score: null,
      verdict: "INSUFFICIENT_DATA",
      explanation: "Live on-device price checked. No shared price history available to rate historical discount.",
      fakeDiscount,
      verifiedDiscountPct,
      verifiedDiscountBasis,
      confidence,
    };
  }

  const low = history.low90d!;
  const high = history.high90d!;
  const med = history.median90d ?? history.avg30d ?? offer.finalPrice;
  const histPos = high > low ? Math.max(0, Math.min(100, (1 - (offer.finalPrice - low) / (high - low)) * 100)) : 50;

  let compScore = 50;
  const validComp = competitorPrices.filter((p) => p > 0);
  if (validComp.length > 0) {
    const minComp = Math.min(...validComp, offer.finalPrice);
    const spread = (offer.finalPrice - minComp) / minComp;
    compScore = Math.max(0, Math.min(100, 100 - spread * 250));
  }

  let total = Math.round(histPos * 0.6 + compScore * 0.4);
  if (offer.availability === "out_of_stock") {
    total = Math.max(0, total - 35);
  }

  let verdict: DealVerdict = "FAIR_PRICE";
  if (total >= 75 && offer.finalPrice <= low * 1.05) {
    verdict = "EXCELLENT_DEAL";
  } else if (total < 45 || offer.finalPrice > med * 1.1) {
    verdict = "NOT_A_GREAT_DEAL";
  }

  return {
    score: total,
    verdict,
    explanation: `Price is ${verifiedDiscountBasis}.`,
    fakeDiscount,
    verifiedDiscountPct,
    verifiedDiscountBasis,
    confidence,
  };
}
