export const BLOCK_MARKERS = [
  "captcha",
  "unusual traffic",
  "automated access",
  "are you a robot",
  "enter the characters you see below",
  "type the characters you see in this image",
  "access denied",
  "request blocked",
  "robot check",
  "verify you are human",
  "please enable cookies",
  "api-services-support@amazon.com",
  "to discuss automated access to amazon data",
  "/errors/validatecaptcha",
] as const;

export function looksBlocked(html: string | null | undefined): boolean {
  if (!html) return false;
  const lowered = html.toLowerCase();
  return BLOCK_MARKERS.some((marker) => lowered.includes(marker));
}
