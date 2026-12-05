import { looksBlocked } from "./blockDetector.js";
import { DEFAULT_FEATURE_FLAGS, DEFAULT_PARSER_CONFIG } from "./config.js";
import type { Fetcher } from "./fetcher.js";
import { canonicalTitle, groupOffersIntoVariants } from "./matching.js";
import { normalizeOfferSpecs } from "./normalize.js";
import { parseRetailerHtml } from "./parsers/index.js";
import { computeHistoryStats } from "./pricing.js";
import { parseQuery } from "./queryParser.js";
import { computeDealScore } from "./scoring.js";
import { DailyRequestBudget } from "./shield/budgetTracker.js";
import { PerRetailerCircuitBreaker } from "./shield/circuitBreaker.js";
import { Singleflight } from "./shield/singleflight.js";
import { MemoryStorage, type KeyValueStorage } from "./shield/storage.js";
import { PerRetailerTokenBucket, ThrottledError } from "./shield/tokenBucket.js";
import { PersistentTtlCache } from "./shield/ttlCache.js";
import type {
  FeatureFlagsConfig,
  NormalizedOffer,
  OrchestratorSearchResult,
  ParsedIntent,
  ParserConfig,
  RawOffer,
  RetailerParserConfig,
  RetailerSearchStatus,
  ScoredProductGroup,
  StoreStatus,
} from "./types.js";

export function canonicalizeQuery(raw: string): string {
  return (raw || "")
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9\s]/g, " ")
    .replace(/([a-z])(\d)/g, "$1 $2")
    .replace(/(\d+)\s+(gb|tb|mb|mah|mp|hz|w|kg|ml|mm|cm)\b/g, "$1$2")
    .trim()
    .replace(/\s+/g, "-");
}

export function buildSearchUrl(retailer: RetailerParserConfig, query: string): string {
  return retailer.searchUrlTemplate.replace("{q}", encodeURIComponent(query.trim()));
}

function toNormalizedOffer(raw: RawOffer, nowDate: Date): NormalizedOffer {
  return {
    storeId: raw.storeId,
    storeName: raw.storeName,
    sourceTitle: raw.sourceTitle,
    url: raw.url,
    finalPrice: raw.finalPrice ?? raw.rawPrice,
    mrp: raw.mrp ?? null,
    currency: raw.currency || "INR",
    availability: raw.availability,
    rating: raw.rating ?? null,
    reviewCount: raw.reviewCount ?? null,
    sku: raw.sku ?? null,
    gtinEan: raw.gtinEan ?? null,
    imageUrl: raw.imageUrl ?? null,
    extractionMethod: raw.extractionMethod,
    checkedAt: raw.checkedAt ? new Date(raw.checkedAt) : nowDate,
    specs: normalizeOfferSpecs(raw),
    matchConfidence: 1.0,
    matchMethod: "new_variant",
  };
}

function matchesIntent(offer: NormalizedOffer, intent: ParsedIntent): boolean {
  if (intent.maxPrice !== null && offer.finalPrice > intent.maxPrice) return false;
  if (intent.minPrice !== null && offer.finalPrice < intent.minPrice) return false;
  if (intent.requiredSpecs.storage && offer.specs.storage && offer.specs.storage !== intent.requiredSpecs.storage) {
    return false;
  }
  if (intent.requiredSpecs.ram && offer.specs.ram && offer.specs.ram !== intent.requiredSpecs.ram) {
    return false;
  }
  if (intent.requiredSpecs.gpu && offer.specs.gpu && offer.specs.gpu !== intent.requiredSpecs.gpu) {
    return false;
  }
  return true;
}

function buildProductGroups(offers: NormalizedOffer[], intent: ParsedIntent): ScoredProductGroup[] {
  const emptyHistory = computeHistoryStats([]);
  const groups = groupOffersIntoVariants(offers, intent.category);

  const scored: ScoredProductGroup[] = groups.map((group) => {
    const sorted = [...group].sort((a, b) => a.finalPrice - b.finalPrice);
    const best = sorted[0];
    const compPrices = sorted.slice(1).map((o) => o.finalPrice);
    const score = computeDealScore(best, emptyHistory, compPrices);
    const title = canonicalTitle(best.specs, best.sourceTitle);
    const variantKey = `${best.storeId}:${best.sku || title.toLowerCase().replace(/\s+/g, "-")}`;
    const img = sorted.find((o) => o.imageUrl)?.imageUrl ?? null;
    return {
      variantKey,
      canonicalTitle: title,
      bestOffer: best,
      offers: sorted,
      score,
      imageUrl: img,
    };
  });

  return scored.sort((a, b) => a.bestOffer.finalPrice - b.bestOffer.finalPrice);
}

export interface SearchOrchestratorDependencies {
  fetcher: Fetcher;
  parserConfig?: ParserConfig;
  featureFlags?: FeatureFlagsConfig;
  storage?: KeyValueStorage;
  rateLimiter?: PerRetailerTokenBucket;
  circuitBreaker?: PerRetailerCircuitBreaker;
  cache?: PersistentTtlCache<OrchestratorSearchResult>;
  singleflight?: Singleflight;
  budget?: DailyRequestBudget;
  now?: () => number;
}

export interface SearchExecutionOptions {
  loadMore?: boolean; // false = top 3 retailers; true = all enabled retailers
  enabledRetailerIds?: string[]; // optional user override
  bypassCache?: boolean;
  maxResultsPerRetailer?: number;
  onProgress?: (partial: OrchestratorSearchResult) => void;
}

export class OnDeviceSearchOrchestrator {
  private readonly fetcher: Fetcher;
  private parserConfig: ParserConfig;
  private featureFlags: FeatureFlagsConfig;
  private readonly rateLimiter: PerRetailerTokenBucket;
  private readonly circuitBreaker: PerRetailerCircuitBreaker;
  private readonly cache: PersistentTtlCache<OrchestratorSearchResult>;
  private readonly singleflight: Singleflight;
  private readonly budget: DailyRequestBudget;
  private readonly now: () => number;

  constructor(deps: SearchOrchestratorDependencies) {
    const storage = deps.storage ?? new MemoryStorage();
    this.now = deps.now ?? (() => Date.now());
    this.fetcher = deps.fetcher;
    this.parserConfig = deps.parserConfig ?? DEFAULT_PARSER_CONFIG;
    this.featureFlags = deps.featureFlags ?? DEFAULT_FEATURE_FLAGS;
    this.rateLimiter = deps.rateLimiter ?? new PerRetailerTokenBucket({ now: this.now });
    this.circuitBreaker = deps.circuitBreaker ?? new PerRetailerCircuitBreaker({ storage, now: this.now });
    this.cache = deps.cache ?? new PersistentTtlCache<OrchestratorSearchResult>({ storage, now: this.now });
    this.singleflight = deps.singleflight ?? new Singleflight();
    this.budget =
      deps.budget ??
      new DailyRequestBudget({ maxPerDay: this.featureFlags.dailyRequestBudget, storage, now: this.now });
  }

  updateConfig(parserConfig?: ParserConfig, featureFlags?: FeatureFlagsConfig): void {
    if (parserConfig) this.parserConfig = parserConfig;
    if (featureFlags) this.featureFlags = featureFlags;
  }

  private getEnabledRetailers(options: SearchExecutionOptions): RetailerParserConfig[] {
    const all = Object.values(this.parserConfig.retailers).sort((a, b) => a.priority - b.priority);
    const enabled = all.filter((r) => {
      if (options.enabledRetailerIds) return options.enabledRetailerIds.includes(r.storeId);
      if (r.storeId === "ajio") return this.featureFlags.enableAjio;
      if (r.storeId === "myntra") return this.featureFlags.enableMyntra;
      return r.enabledByDefault;
    });
    return options.loadMore ? enabled : enabled.slice(0, 3);
  }

  async search(query: string, options: SearchExecutionOptions = {}): Promise<OrchestratorSearchResult> {
    const canonical = canonicalizeQuery(query);
    const cacheKey = `${canonical}|${options.loadMore ? "all" : "top3"}`;

    if (!options.bypassCache) {
      const cached = await this.cache.get(cacheKey);
      if (cached && !cached.isStale) {
        return {
          ...cached.value,
          fromCache: true,
          staleFallback: false,
          budgetRemaining: await this.budget.remaining(),
        };
      }
    }

    return this.singleflight.do(cacheKey, async () => {
      if (!options.bypassCache) {
        const cached = await this.cache.get(cacheKey);
        if (cached && !cached.isStale) {
          return {
            ...cached.value,
            fromCache: true,
            staleFallback: false,
            budgetRemaining: await this.budget.remaining(),
          };
        }
      }

      const intent = parseQuery(query);
      const searchQuery = intent.cleanQuery || query;
      const retailers = this.getEnabledRetailers(options);
      const maxPerStore = options.maxResultsPerRetailer ?? 8;

      const allOffers: NormalizedOffer[] = [];
      const statuses: RetailerSearchStatus[] = [];

      const emitProgress = async () => {
        if (!options.onProgress) return;
        options.onProgress({
          query,
          canonicalQuery: canonical,
          intent,
          products: buildProductGroups(allOffers, intent),
          retailerStatuses: [...statuses],
          checkedAt: new Date(this.now()).toISOString(),
          fromCache: false,
          staleFallback: false,
          budgetRemaining: await this.budget.remaining(),
        });
      };

      await Promise.all(
        retailers.map(async (retailer) => {
          const t0 = this.now();
          const searchUrl = buildSearchUrl(retailer, searchQuery);

          if (retailer.strategy === "linkout_only") {
            statuses.push({
              storeId: retailer.storeId,
              storeName: retailer.storeName,
              status: "linkout_only",
              offerCount: 0,
              elapsedMs: 0,
              searchUrl,
            });
            await emitProgress();
            return;
          }

          const breakerAllowed = await this.circuitBreaker.allowRequest(retailer.storeId);
          if (!breakerAllowed) {
            statuses.push({
              storeId: retailer.storeId,
              storeName: retailer.storeName,
              status: "breaker_open",
              offerCount: 0,
              elapsedMs: this.now() - t0,
              searchUrl,
              errorMessage: "Circuit breaker open (20m cooldown)",
            });
            await emitProgress();
            return;
          }

          const hasBudget = await this.budget.tryConsume(1);
          if (!hasBudget) {
            statuses.push({
              storeId: retailer.storeId,
              storeName: retailer.storeName,
              status: "throttled",
              offerCount: 0,
              elapsedMs: this.now() - t0,
              searchUrl,
              errorMessage: "Daily device search budget reached",
            });
            await emitProgress();
            return;
          }

          try {
            await this.rateLimiter.acquire(retailer.storeId);
          } catch (err) {
            if (err instanceof ThrottledError) {
              statuses.push({
                storeId: retailer.storeId,
                storeName: retailer.storeName,
                status: "throttled",
                offerCount: 0,
                elapsedMs: this.now() - t0,
                searchUrl,
                errorMessage: err.message,
              });
              await emitProgress();
              return;
            }
            throw err;
          }

          let status: StoreStatus = "ok";
          let httpStatus: number | null = null;
          let errorMessage: string | null = null;
          let parsedCount = 0;

          try {
            const fetchRes = await this.fetcher.fetchHtml(searchUrl, {
              strategy: retailer.strategy,
              timeoutMs: 12_000,
              settleDelayMs: retailer.settleDelayMs,
              readySelector: retailer.readySelector,
            });
            httpStatus = fetchRes.status;

            if (fetchRes.timedOut || fetchRes.status === 408) {
              status = "timeout";
              errorMessage = fetchRes.errorMessage || "Request timed out";
              await this.circuitBreaker.recordFailure(retailer.storeId, "timeout");
            } else if (fetchRes.status === 403 || fetchRes.status === 429) {
              status = "blocked";
              errorMessage = `HTTP ${fetchRes.status}`;
              await this.circuitBreaker.recordFailure(retailer.storeId, `http_${fetchRes.status}`);
            } else if (!fetchRes.html) {
              status = "blocked";
              errorMessage = fetchRes.errorMessage || "Empty HTML response";
              await this.circuitBreaker.recordFailure(retailer.storeId, "empty_html");
            } else if (looksBlocked(fetchRes.html)) {
              status = "captcha";
              errorMessage = "CAPTCHA or bot check detected";
              await this.circuitBreaker.recordFailure(retailer.storeId, "captcha");
            } else {
              const rawOffers = parseRetailerHtml(retailer.storeId, fetchRes.html, maxPerStore, retailer);
              await this.circuitBreaker.recordSuccess(retailer.storeId);
              if (rawOffers.length === 0) {
                status = "no_results";
              } else {
                const nowDate = new Date(this.now());
                const filtered = rawOffers
                  .map((r) => toNormalizedOffer(r, nowDate))
                  .filter((o) => matchesIntent(o, intent));
                allOffers.push(...filtered);
                parsedCount = filtered.length;
                status = filtered.length > 0 ? "ok" : "no_results";
              }
            }
          } catch (err) {
            status = "parse_error";
            errorMessage = err instanceof Error ? err.message : String(err);
            await this.circuitBreaker.recordFailure(retailer.storeId, "exception");
          }

          statuses.push({
            storeId: retailer.storeId,
            storeName: retailer.storeName,
            status,
            offerCount: parsedCount,
            elapsedMs: this.now() - t0,
            searchUrl,
            httpStatus,
            errorMessage,
          });
          await emitProgress();
        })
      );

      const anySuccess = statuses.some((s) => s.status === "ok" || s.status === "no_results");
      if (!anySuccess && allOffers.length === 0) {
        const staleEntry = await this.cache.get(cacheKey);
        if (staleEntry) {
          return {
            ...staleEntry.value,
            retailerStatuses: statuses,
            fromCache: true,
            staleFallback: true,
            budgetRemaining: await this.budget.remaining(),
          };
        }
      }

      const finalResult: OrchestratorSearchResult = {
        query,
        canonicalQuery: canonical,
        intent,
        products: buildProductGroups(allOffers, intent),
        retailerStatuses: statuses,
        checkedAt: new Date(this.now()).toISOString(),
        fromCache: false,
        staleFallback: false,
        budgetRemaining: await this.budget.remaining(),
      };

      if (anySuccess) {
        await this.cache.set(cacheKey, finalResult);
      }

      return finalResult;
    });
  }
}
