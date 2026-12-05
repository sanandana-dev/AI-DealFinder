export const TRUSTED_IMAGE_DOMAINS = [
  "media-amazon.com",
  "ssl-images-amazon.com",
  "images-amazon.com",
  "flixcart.com",
  "sdlcdn.com",
  "croma.com",
  "tatacliq.com",
  "reliancedigital.in",
  "desidime.com",
  "tatadigital.com",
  "myntassets.com",
  "ajio.com",
  "meesho.com",
] as const;

export const REJECT_KEYWORDS = [
  "logo",
  "banner",
  "advertisement",
  "ad-unit",
  "ad_unit",
  "adunit",
  "favicon",
  "tracking_pixel",
  "tracking-pixel",
  "spacer",
  "1x1",
  "badge",
  "placeholder",
  "default-image",
  "deal-default.svg",
  "sprite",
  "icon-",
  "loading.gif",
  "spinner",
  "empty.gif",
  "fk-header",
  "fa_8e46ec.png",
  "plus-brand",
] as const;

const TRACKING_PIXEL_RE =
  /\b(?:tracking[-_]?pixel|pixel\.gif|pixel\.png|1x1[-_]?pixel)\b|\/(?:pixel|tracking)\.(?:gif|png|jpe?g)/i;

export function validateImageUrl(url: string | null | undefined, _storeId?: string): boolean {
  if (!url || typeof url !== "string") return false;
  const urlStr = url.trim();
  if (!urlStr) return false;
  if (!urlStr.startsWith("http://") && !urlStr.startsWith("https://")) return false;

  const lowered = urlStr.toLowerCase();
  if (lowered.endsWith(".svg") || lowered.includes(".svg?")) return false;

  let host = "";
  try {
    const parsed = new URL(urlStr);
    host = (parsed.hostname || "").toLowerCase();
    if (!host) return false;
  } catch {
    return false;
  }

  const isTrusted = TRUSTED_IMAGE_DOMAINS.some((d) => host === d || host.endsWith("." + d));
  if (isTrusted) {
    const badAssets = ["fa_8e46ec", "plus-brand", "fk-header", ".svg", "deal-default.svg"];
    if (badAssets.some((b) => lowered.includes(b))) return false;
  } else {
    if (TRACKING_PIXEL_RE.test(lowered)) return false;
    for (const kw of REJECT_KEYWORDS) {
      if (lowered.includes(kw)) return false;
    }
  }

  return urlStr.length >= 12;
}
