export interface OfferItem {
  store_id: string;
  store_name: string;
  url: string;
  affiliate_url?: string | null;
  final_price: number;
  mrp?: number | null;
  availability: string;
  seller_name?: string | null;
  image_url?: string | null;
  checked_at: string;
}

export interface ScoredOffer {
  offer: OfferItem;
  verdict: string;
  deal_score?: number | null;
  explanation?: string;
  fake_discount?: {
    is_fake_discount: boolean;
    advertised_discount_pct: number;
    warning_message?: string | null;
  };
}

export interface VariantResult {
  variant_key: string;
  canonical_title: string;
  brand?: string | null;
  category?: string | null;
  image_url?: string | null;
  best_offer: ScoredOffer;
  all_offers: ScoredOffer[];
  total_offers: number;
}

export interface SearchApiResponse {
  query: string;
  status: string;
  total_matches: number;
  results: VariantResult[];
  data_freshness?: string | null;
  last_updated?: string | null;
  discovery?: {
    status: string;
    task_id: string | null;
    stores_pending: number;
  } | null;
}

export interface DiscoveryPollResponse {
  task_id: string;
  query: string;
  status: string;
  per_store_progress: Record<string, string>;
  result_counts: Record<string, number>;
  error_summary?: string | null;
}

export interface HistoryPoint {
  observed_at: string;
  price: number;
  mrp?: number | null;
  store_id?: string;
}

const API_BASE = "/api/v1";

export async function searchProducts(params: {
  q: string;
  category?: string;
  min_price?: string;
  max_price?: string;
  brand?: string;
  sort_by?: string;
}): Promise<SearchApiResponse> {
  const sp = new URLSearchParams();
  sp.set("q", params.q);
  if (params.category) sp.set("category", params.category);
  if (params.min_price) sp.set("min_price", params.min_price);
  if (params.max_price) sp.set("max_price", params.max_price);
  if (params.brand) sp.set("brand", params.brand);
  if (params.sort_by) sp.set("sort_by", params.sort_by);
  const res = await fetch(`${API_BASE}/search?${sp.toString()}`);
  if (!res.ok) throw new Error(`Search failed (${res.status})`);
  return res.json();
}

export async function pollDiscoveryTask(taskId: string): Promise<DiscoveryPollResponse> {
  const res = await fetch(`${API_BASE}/discovery/${encodeURIComponent(taskId)}`);
  if (!res.ok) throw new Error(`Discovery poll failed (${res.status})`);
  return res.json();
}

export async function fetchCategories(): Promise<Array<{ slug: string; display_name: string; icon?: string }>> {
  const res = await fetch(`${API_BASE}/categories`);
  if (!res.ok) return [];
  const data = await res.json();
  return Array.isArray(data) ? data : data.categories || [];
}

export async function fetchTopDeals(): Promise<Array<Record<string, unknown>>> {
  const res = await fetch(`${API_BASE}/deals?limit=12`);
  if (!res.ok) return [];
  const data = await res.json();
  return Array.isArray(data) ? data : data.deals || [];
}

export async function fetchProductHistory(variantKey: string): Promise<HistoryPoint[]> {
  const res = await fetch(`${API_BASE}/products/${encodeURIComponent(variantKey)}/history`);
  if (!res.ok) return [];
  const data = await res.json();
  return Array.isArray(data) ? data : data.points || data.history || [];
}

export async function fetchAdminStoreHealth(adminKey: string): Promise<{
  stores: Array<Record<string, unknown>>;
  domain_pause?: Record<string, { status: string; last_reason?: string }>;
}> {
  const res = await fetch(`${API_BASE}/admin/store-health`, {
    headers: { "X-Admin-Key": adminKey },
  });
  if (!res.ok) throw new Error(`Admin request failed (${res.status})`);
  return res.json();
}

export async function toggleDomainPause(domain: string, pause: boolean, adminKey: string): Promise<void> {
  const action = pause ? "pause" : "resume";
  const res = await fetch(`${API_BASE}/admin/domains/${encodeURIComponent(domain)}/${action}`, {
    method: "POST",
    headers: { "X-Admin-Key": adminKey },
  });
  if (!res.ok) throw new Error(`Failed to ${action} ${domain}`);
}
