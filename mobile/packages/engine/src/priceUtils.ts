const CURRENCY_PRICE_RE = /(?:₹|rs\.?|inr)\s*([\d,]+(?:\.\d{1,2})?)/i;
const DISCOUNT_RE = /(\d{1,3}(?:\.\d+)?)\s*%\s*(?:off|discount)?/i;

export function parsePrice(text: string | null | undefined): number | null {
  if (!text) return null;
  const cleaned = text.replace(/\u00a0/g, " ").trim();
  const lower = cleaned.toLowerCase();
  if (lower.includes("sold out") || lower.includes("unavailable") || lower.includes("out of stock")) {
    return null;
  }

  const m = CURRENCY_PRICE_RE.exec(cleaned);
  if (m) {
    const digits = m[1].replace(/,/g, "");
    const val = Number.parseFloat(digits);
    return Number.isFinite(val) && val > 0 ? val : null;
  }

  const stripped = cleaned.replace(/,/g, "").trim();
  if (/^\d+(?:\.\d{1,2})?$/.test(stripped)) {
    const val = Number.parseFloat(stripped);
    return Number.isFinite(val) && val > 0 ? val : null;
  }

  return null;
}

export function parseDiscountPct(text: string | null | undefined): number | null {
  if (!text) return null;
  const m = DISCOUNT_RE.exec(text);
  if (!m) return null;
  const val = Number.parseFloat(m[1]);
  return Number.isFinite(val) ? val : null;
}
