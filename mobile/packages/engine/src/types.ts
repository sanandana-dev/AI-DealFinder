export type Availability = "in_stock" | "out_of_stock" | "preorder" | "unknown";

export type ExtractionMethod = "structured_data" | "css_selector" | "fallback_text";

export type StoreStatus =
  | "ok"
  | "no_results"
  | "throttled"
  | "blocked"
  | "captcha"
  | "parse_error"
  | "breaker_open"
  | "disabled"
  | "timeout"
  | "linkout_only";

export type FetchStrategy = "native" | "webview" | "native_then_webview" | "linkout_only";

export interface RawOffer {
  storeId: string;
  storeName: string;
  sourceTitle: string;
  url: string;
  rawPrice: number;
  finalPrice?: number;
  mrp?: number | null;
  currency?: string;
  availability: Availability;
  rating?: number | null;
  productRating?: number | null;
  reviewCount?: number | null;
  sku?: string | null;
  gtinEan?: string | null;
  brand?: string | null;
  imageUrl?: string | null;
  rawSpecs?: Record<string, string>;
  extractionMethod: ExtractionMethod;
  checkedAt?: string;
}

export interface NormalizedSpecs {
  brand: string | null;
  model: string | null;
  storage: string | null;
  ram: string | null;
  color: string | null;
  colorRaw: string | null;
  gpu: string | null;
  screenSize: string | null;
  cpu: string | null;
  generation: string | null;
  bundle: string | null;
  productType: string | null;
  specSources: Record<string, string>;
}

export interface NormalizedOffer {
  storeId: string;
  storeName: string;
  sourceTitle: string;
  url: string;
  finalPrice: number;
  mrp: number | null;
  currency: string;
  availability: Availability;
  rating: number | null;
  reviewCount: number | null;
  sku: string | null;
  gtinEan: string | null;
  imageUrl: string | null;
  extractionMethod: ExtractionMethod;
  checkedAt: Date;
  specs: NormalizedSpecs;
  matchConfidence: number;
  matchMethod: string;
}

export interface ParsedIntent {
  rawQuery: string;
  cleanQuery: string;
  category: string | null;
  subcategory: string | null;
  brand: string | null;
  minPrice: number | null;
  maxPrice: number | null;
  requiredSpecs: Record<string, string>;
  requestedProductType: string | null;
  useCase: string | null;
}

export interface PricePoint {
  observedAt: Date;
  price: number;
  mrp?: number | null;
  storeId?: string;
}

export interface HistoryStats {
  sufficient: boolean;
  daysOfData: number;
  observedDays: number;
  observationCount?: number;
  avg30d: number | null;
  avg90d: number | null;
  low90d: number | null;
  high90d: number | null;
  median90d: number | null;
  q1_90d: number | null;
  q3_90d: number | null;
  trend: "rising" | "falling" | "flat" | "insufficient_data";
  volatility: number;
}

export interface FakeDiscountFlag {
  isFakeDiscount: boolean;
  advertisedDiscountPct: number;
  realDiscountVs30dPct: number | null;
  warningMessage: string | null;
}

export interface ConfidenceBreakdown {
  freshnessWeight: number;
  extractionWeight: number;
  matchWeight: number;
  sourceStatusWeight: number;
  overall: number;
}

export type DealVerdict =
  | "EXCELLENT_DEAL"
  | "FAIR_PRICE"
  | "NOT_A_GREAT_DEAL"
  | "INSUFFICIENT_DATA";

export interface DealScoreOutput {
  score: number | null;
  verdict: DealVerdict;
  explanation: string;
  fakeDiscount: FakeDiscountFlag;
  verifiedDiscountPct: number | null;
  verifiedDiscountBasis: string;
  confidence: ConfidenceBreakdown;
}

export interface RetailerParserSelectors {
  cardSelectors: string[];
  titleSelectors: string[];
  linkSelectors: string[];
  priceSelectors: string[];
  mrpSelectors: string[];
  imageSelectors: string[];
}

export interface RetailerParserConfig {
  storeId: string;
  storeName: string;
  baseUrl: string;
  searchUrlTemplate: string;
  strategy: FetchStrategy;
  priority: number;
  enabledByDefault: boolean;
  settleDelayMs: number;
  readySelector?: string;
  selectors: RetailerParserSelectors;
}

export interface ParserConfig {
  schemaVersion: number;
  minAppVersion: string;
  updatedAt: string;
  retailers: Record<string, RetailerParserConfig>;
}

export interface FeatureFlagsConfig {
  schemaVersion: number;
  minAppVersion: string;
  enableAjio: boolean;
  enableMyntra: boolean;
  dailyRequestBudget: number;
}

export interface RetailerSearchStatus {
  storeId: string;
  storeName: string;
  status: StoreStatus;
  offerCount: number;
  elapsedMs: number;
  searchUrl: string;
  httpStatus?: number | null;
  errorMessage?: string | null;
}

export interface ScoredProductGroup {
  variantKey: string;
  canonicalTitle: string;
  bestOffer: NormalizedOffer;
  offers: NormalizedOffer[];
  score: DealScoreOutput;
  imageUrl: string | null;
}

export interface OrchestratorSearchResult {
  query: string;
  canonicalQuery: string;
  intent: ParsedIntent;
  products: ScoredProductGroup[];
  retailerStatuses: RetailerSearchStatus[];
  checkedAt: string;
  fromCache: boolean;
  staleFallback: boolean;
  budgetRemaining: number;
}
