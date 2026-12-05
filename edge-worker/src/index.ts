/**
 * DealFinder Edge Shield — Cloudflare Worker (Zero-Cost Tier)
 *
 * Sits in front of the FastAPI origin to absorb concurrent duplicate searches:
 * 1. Normalizes ?q= into a canonical cache key (e.g. "iPhone 15 128GB" -> "iphone-15-128gb").
 * 2. Caches 200 OK search responses in caches.default for 15 minutes (max-age=900, stale-while-revalidate=3600).
 * 3. Forwards X-Canonical-Query to FastAPI on cache misses.
 */

export interface Env {
  ORIGIN_URL: string;
  EDGE_CACHE_TTL_SECONDS?: string;
  EDGE_SWR_TTL_SECONDS?: string;
}

const SEARCH_PATHS = new Set([
  "/api/v1/search",
  "/api/search",
  "/api/v1/products/search",
  "/api/v1/deals/search",
  "/api/deals/search",
]);

const ALLOWED_CACHE_PARAMS = [
  "category",
  "subcategory",
  "min_price",
  "max_price",
  "brand",
  "min_deal_score",
  "sort_by",
  "sort",
  "stores",
  "card",
  "page",
  "per_page",
];

/**
 * Normalize raw search queries so variants like:
 *   "iPhone 15 128GB", "iphone 15 128 gb", "Iphone15!"
 * produce consistent, slugified canonical keys.
 */
export function normalizeQuery(raw: string): string {
  if (!raw) return "";
  let s = raw.toLowerCase().trim();
  // Strip special characters except alphanumeric and whitespace
  s = s.replace(/[^a-z0-9\s]/g, " ");
  // Separate letter->digit boundaries (e.g. "iphone15" -> "iphone 15")
  s = s.replace(/([a-z])(\d)/g, "$1 $2");
  // Collapse "<number> <unit>" (e.g. "128 gb" -> "128gb", "5000 mah" -> "5000mah")
  s = s.replace(/(\d+)\s+(gb|tb|mb|mah|mp|hz|w|kg|ml|mm|cm)\b/g, "$1$2");
  // Collapse multiple spaces and join with hyphens
  return s.trim().replace(/\s+/g, "-");
}

function buildCanonicalCacheRequest(requestUrl: URL, canonicalQuery: string): Request {
  const cacheUrl = new URL(requestUrl.origin + requestUrl.pathname);
  cacheUrl.searchParams.set("q", canonicalQuery);

  // Include sorted deterministic filter params so filtered queries don't collide
  for (const param of ALLOWED_CACHE_PARAMS) {
    const val = requestUrl.searchParams.get(param);
    if (val !== null && val.trim() !== "") {
      cacheUrl.searchParams.set(param, val.trim().toLowerCase());
    }
  }

  return new Request(cacheUrl.toString(), { method: "GET" });
}

function withCorsHeaders(headers: Headers): Headers {
  const out = new Headers(headers);
  out.set("Access-Control-Allow-Origin", "*");
  out.set("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
  out.set("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Canonical-Query");
  return out;
}

export default {
  async fetch(request: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: withCorsHeaders(new Headers()) });
    }

    const url = new URL(request.url);
    const originBase = (env.ORIGIN_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");
    const upstreamUrl = new URL(url.pathname + url.search, originBase);

    const isSearchGet = request.method === "GET" && SEARCH_PATHS.has(url.pathname);
    const rawQuery = url.searchParams.get("q") || "";
    const forceRefresh = url.searchParams.get("refresh") === "true" || url.searchParams.get("use_cache") === "false";

    // Pass through non-search requests or explicit bypasses directly to origin
    if (!isSearchGet || !rawQuery.trim()) {
      const proxyReq = new Request(upstreamUrl.toString(), request);
      const originResp = await fetch(proxyReq);
      const respHeaders = withCorsHeaders(originResp.headers);
      respHeaders.set("X-Edge-Cache", "BYPASS");
      return new Response(originResp.body, {
        status: originResp.status,
        statusText: originResp.statusText,
        headers: respHeaders,
      });
    }

    const canonicalQuery = normalizeQuery(rawQuery);
    const cache = (caches as unknown as { default: Cache }).default;
    const cacheKeyReq = buildCanonicalCacheRequest(url, canonicalQuery);

    // 1. Check Cloudflare Edge Cache unless explicit refresh requested
    if (!forceRefresh) {
      const cachedResp = await cache.match(cacheKeyReq);
      if (cachedResp) {
        const hitHeaders = withCorsHeaders(cachedResp.headers);
        hitHeaders.set("X-Edge-Cache", "HIT");
        hitHeaders.set("X-Canonical-Query", canonicalQuery);
        return new Response(cachedResp.body, {
          status: cachedResp.status,
          statusText: cachedResp.statusText,
          headers: hitHeaders,
        });
      }
    }

    // 2. Cache MISS: Forward to FastAPI origin with X-Canonical-Query
    const upstreamHeaders = new Headers(request.headers);
    upstreamHeaders.set("X-Canonical-Query", canonicalQuery);

    const originResp = await fetch(upstreamUrl.toString(), {
      method: "GET",
      headers: upstreamHeaders,
    });

    const maxAge = Number(env.EDGE_CACHE_TTL_SECONDS || "900");
    const swrAge = Number(env.EDGE_SWR_TTL_SECONDS || "3600");

    const respHeaders = withCorsHeaders(originResp.headers);
    respHeaders.set("X-Edge-Cache", forceRefresh ? "BYPASS" : "MISS");
    respHeaders.set("X-Canonical-Query", canonicalQuery);

    const bodyText = await originResp.text();

    // Only cache successful 200 responses
    if (originResp.status === 200 && !forceRefresh) {
      respHeaders.set("Cache-Control", `public, max-age=${maxAge}, stale-while-revalidate=${swrAge}`);
      const cacheableResp = new Response(bodyText, {
        status: 200,
        headers: respHeaders,
      });
      ctx.waitUntil(cache.put(cacheKeyReq, cacheableResp.clone()));
    }

    return new Response(bodyText, {
      status: originResp.status,
      statusText: originResp.statusText,
      headers: respHeaders,
    });
  },
};
