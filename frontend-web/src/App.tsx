import React, { useEffect, useState } from "react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import {
  fetchAdminStoreHealth,
  fetchCategories,
  fetchProductHistory,
  fetchTopDeals,
  pollDiscoveryTask,
  searchProducts,
  toggleDomainPause,
  type VariantResult,
} from "./api";
import { PriceHistoryChart } from "./components/PriceHistoryChart";
import { formatRelativeChecked, ProductCard } from "./components/ProductCard";

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 60_000, retry: 1 } },
});

type View = "home" | "search" | "detail" | "deals" | "admin";

function parseRouteFromHash(): { view: View; q: string; sort: string; minP: string; maxP: string; brand: string } {
  const raw = window.location.hash || "#/";
  const [path, qs] = raw.split("?");
  const sp = new URLSearchParams(qs || "");
  if (path.startsWith("#/search")) {
    return {
      view: "search",
      q: sp.get("q") || "",
      sort: sp.get("sort") || "deal_score_desc",
      minP: sp.get("min_price") || "",
      maxP: sp.get("max_price") || "",
      brand: sp.get("brand") || "",
    };
  }
  if (path.startsWith("#/deals")) return { view: "deals", q: "", sort: "deal_score_desc", minP: "", maxP: "", brand: "" };
  if (path.startsWith("#/admin")) return { view: "admin", q: "", sort: "deal_score_desc", minP: "", maxP: "", brand: "" };
  return { view: "home", q: "", sort: "deal_score_desc", minP: "", maxP: "", brand: "" };
}

const DealFinderShell: React.FC = () => {
  const [dark, setDark] = useState(false);
  const [route, setRoute] = useState(parseRouteFromHash);
  const [searchInput, setSearchInput] = useState(route.q);
  const [selectedProduct, setSelectedProduct] = useState<VariantResult | null>(null);
  const [adminKey, setAdminKey] = useState("");

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
  }, [dark]);

  useEffect(() => {
    const onHash = () => {
      const next = parseRouteFromHash();
      setRoute(next);
      if (next.q) setSearchInput(next.q);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const navigateSearch = (q: string, sort = route.sort, minP = route.minP, maxP = route.maxP, brand = route.brand) => {
    const sp = new URLSearchParams();
    sp.set("q", q);
    if (sort) sp.set("sort", sort);
    if (minP) sp.set("min_price", minP);
    if (maxP) sp.set("max_price", maxP);
    if (brand) sp.set("brand", brand);
    window.location.hash = `#/search?${sp.toString()}`;
  };

  const categoriesQuery = useQuery({ queryKey: ["categories"], queryFn: fetchCategories });
  const topDealsQuery = useQuery({ queryKey: ["deals"], queryFn: fetchTopDeals });

  const searchQuery = useQuery({
    queryKey: ["search", route.q, route.sort, route.minP, route.maxP, route.brand],
    queryFn: () =>
      searchProducts({
        q: route.q,
        sort_by: route.sort,
        min_price: route.minP || undefined,
        max_price: route.maxP || undefined,
        brand: route.brand || undefined,
      }),
    enabled: route.view === "search" && route.q.trim().length >= 2,
  });

  const discoveryTaskId = searchQuery.data?.discovery?.task_id || null;
  const discoveryQuery = useQuery({
    queryKey: ["discovery", discoveryTaskId],
    queryFn: () => pollDiscoveryTask(discoveryTaskId!),
    enabled: Boolean(discoveryTaskId),
    refetchInterval: (query) => {
      const st = query.state.data?.status;
      return st === "pending" || st === "running" ? 2500 : false;
    },
  });

  const historyQuery = useQuery({
    queryKey: ["history", selectedProduct?.variant_key],
    queryFn: () => fetchProductHistory(selectedProduct!.variant_key),
    enabled: route.view === "detail" && Boolean(selectedProduct?.variant_key),
  });

  const adminQuery = useQuery({
    queryKey: ["admin-health", adminKey],
    queryFn: () => fetchAdminStoreHealth(adminKey),
    enabled: route.view === "admin" && adminKey.length > 0,
  });

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const q = searchInput.trim();
    if (q.length >= 2) navigateSearch(q, "deal_score_desc", "", "", "");
  };

  return (
    <div className="min-h-screen flex flex-col bg-stone-50 text-stone-900 dark:bg-stone-950 dark:text-stone-100">
      <header className="border-b border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 sticky top-0 z-20">
        <div className="max-w-6xl mx-auto px-4 py-3 flex flex-wrap items-center justify-between gap-3">
          <a href="#/" className="font-semibold text-lg text-teal-800 dark:text-teal-400">
            DealFinder
          </a>
          <form onSubmit={handleSearchSubmit} className="flex-1 max-w-xl flex gap-2" role="search">
            <label htmlFor="global-search" className="sr-only">Search products</label>
            <input
              id="global-search"
              type="search"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Search phones, laptops, TVs, headphones..."
              className="w-full min-h-[40px] px-3 rounded-md border border-stone-300 dark:border-stone-700 bg-white dark:bg-stone-950 text-sm focus:outline-none focus:ring-2 focus:ring-teal-700"
            />
            <button
              type="submit"
              className="min-h-[40px] px-4 rounded-md bg-teal-700 hover:bg-teal-800 text-white text-sm font-medium"
            >
              Search
            </button>
          </form>
          <nav className="flex items-center gap-4 text-sm">
            <a href="#/deals" className="hover:text-teal-700">Top Deals</a>
            <a href="#/admin" className="hover:text-teal-700">Admin</a>
            <button
              type="button"
              onClick={() => setDark((d) => !d)}
              className="px-2.5 py-1.5 rounded border border-stone-300 dark:border-stone-700 text-xs"
              aria-label="Toggle color theme"
            >
              {dark ? "Light" : "Dark"}
            </button>
          </nav>
        </div>
      </header>

      <main className="flex-1 max-w-6xl w-full mx-auto px-4 py-6">
        {route.view === "home" && (
          <section className="space-y-8">
            <div className="rounded-xl border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 p-6">
              <h1 className="text-2xl font-semibold">Compare verified Indian store prices</h1>
              <p className="text-sm text-stone-600 dark:text-stone-400 mt-1">
                Results come from observed store listings with timestamps. Verified discounts require same-store price history.
              </p>
              <div className="flex flex-wrap gap-2 mt-4">
                {(categoriesQuery.data || []).slice(0, 8).map((c) => (
                  <button
                    key={c.slug}
                    type="button"
                    onClick={() => navigateSearch(c.display_name)}
                    className="px-3 py-1.5 rounded-full border border-stone-200 dark:border-stone-700 text-xs bg-stone-50 dark:bg-stone-800 hover:border-teal-700"
                  >
                    {c.display_name}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <h2 className="text-lg font-semibold mb-3">Recent Catalog Deals</h2>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                {(topDealsQuery.data || []).slice(0, 8).map((d, idx) => (
                  <div key={idx} className="rounded-lg border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 p-4 text-sm">
                    <div className="font-medium line-clamp-2">{String(d.product_title || d.title || "Product")}</div>
                    <div className="mt-2 font-semibold">₹{Number(d.current_price || d.price || 0).toLocaleString("en-IN")}</div>
                    <div className="text-xs text-stone-500 mt-1">{String(d.store_name || d.store_id || "")}</div>
                  </div>
                ))}
              </div>
            </div>
          </section>
        )}

        {route.view === "search" && (
          <section className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 bg-white dark:bg-stone-900 p-4 rounded-lg border border-stone-200 dark:border-stone-800">
              <div>
                <h1 className="text-lg font-semibold">Results for &ldquo;{route.q}&rdquo;</h1>
                <p className="text-xs text-stone-500">
                  Freshness: {searchQuery.data?.data_freshness || "checking"}
                  {searchQuery.data?.last_updated ? ` · ${formatRelativeChecked(searchQuery.data.last_updated)}` : ""}
                </p>
              </div>
              <div className="flex flex-wrap gap-2 text-xs">
                <input
                  type="number"
                  placeholder="Min ₹"
                  defaultValue={route.minP}
                  onBlur={(e) => navigateSearch(route.q, route.sort, e.target.value, route.maxP, route.brand)}
                  className="w-24 px-2 py-1.5 rounded border border-stone-300 dark:border-stone-700 bg-transparent"
                  aria-label="Minimum price"
                />
                <input
                  type="number"
                  placeholder="Max ₹"
                  defaultValue={route.maxP}
                  onBlur={(e) => navigateSearch(route.q, route.sort, route.minP, e.target.value, route.brand)}
                  className="w-24 px-2 py-1.5 rounded border border-stone-300 dark:border-stone-700 bg-transparent"
                  aria-label="Maximum price"
                />
                <select
                  value={route.sort}
                  onChange={(e) => navigateSearch(route.q, e.target.value, route.minP, route.maxP, route.brand)}
                  className="px-2 py-1.5 rounded border border-stone-300 dark:border-stone-700 bg-white dark:bg-stone-950"
                  aria-label="Sort results"
                >
                  <option value="deal_score_desc">Relevance</option>
                  <option value="price_asc">Price: Low to High</option>
                  <option value="freshness_desc">Most Recently Checked</option>
                </select>
              </div>
            </div>

            {discoveryTaskId && (discoveryQuery.data?.status === "pending" || discoveryQuery.data?.status === "running") && (
              <div className="rounded-lg border border-teal-200 bg-teal-50 dark:bg-teal-950/40 dark:border-teal-800 p-3 text-sm text-teal-900 dark:text-teal-200" aria-live="polite">
                Checking more stores in the background (task {discoveryTaskId})… Results will update automatically.
              </div>
            )}

            {searchQuery.isLoading && <p className="text-sm text-stone-500">Loading catalog matches…</p>}
            {searchQuery.isError && <p className="text-sm text-red-700">Failed to load search results.</p>}

            {!searchQuery.isLoading && (searchQuery.data?.results?.length ?? 0) === 0 && (
              <div className="rounded-lg border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 p-8 text-center text-sm text-stone-600 dark:text-stone-400">
                No verified listings matched &ldquo;{route.q}&rdquo; yet.
              </div>
            )}

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
              {(searchQuery.data?.results || []).map((item) => (
                <ProductCard
                  key={item.variant_key}
                  item={item}
                  onSelect={(prod) => {
                    setSelectedProduct(prod);
                    setRoute({ ...route, view: "detail" });
                  }}
                />
              ))}
            </div>
          </section>
        )}

        {route.view === "detail" && selectedProduct && (
          <section className="space-y-6">
            <button
              type="button"
              onClick={() => setRoute(parseRouteFromHash())}
              className="text-sm text-teal-700 hover:underline"
            >
              ← Back to results
            </button>

            <div className="rounded-xl border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 p-6 space-y-4">
              <h1 className="text-xl font-semibold">{selectedProduct.canonical_title}</h1>
              <p className="text-sm text-stone-600 dark:text-stone-400">
                {selectedProduct.best_offer.explanation || "Not enough same-store history yet to verify historical discount."}
              </p>

              <h2 className="text-base font-semibold pt-2">Store Comparison</h2>
              <div className="overflow-x-auto">
                <table className="w-full text-sm text-left border-collapse">
                  <thead>
                    <tr className="border-b border-stone-200 dark:border-stone-800 text-xs text-stone-500">
                      <th className="py-2 pr-4">Store</th>
                      <th className="py-2 pr-4">Price</th>
                      <th className="py-2 pr-4">MRP</th>
                      <th className="py-2 pr-4">Seller</th>
                      <th className="py-2 pr-4">Last Checked</th>
                      <th className="py-2">Link</th>
                    </tr>
                  </thead>
                  <tbody>
                    {selectedProduct.all_offers.map((so, i) => (
                      <tr key={i} className="border-b border-stone-100 dark:border-stone-800">
                        <td className="py-2 pr-4 font-medium">{so.offer.store_name}</td>
                        <td className="py-2 pr-4 font-semibold">₹{so.offer.final_price.toLocaleString("en-IN")}</td>
                        <td className="py-2 pr-4 text-stone-500">{so.offer.mrp ? `₹${so.offer.mrp.toLocaleString("en-IN")}` : "—"}</td>
                        <td className="py-2 pr-4">{so.offer.seller_name || "Not listed"}</td>
                        <td className="py-2 pr-4 text-xs text-stone-500">{formatRelativeChecked(so.offer.checked_at)}</td>
                        <td className="py-2">
                          <a
                            href={so.offer.affiliate_url || so.offer.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-teal-700 hover:underline font-medium"
                          >
                            Visit store ↗
                          </a>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="text-xs text-stone-500">
                Disclosure: Outbound store links may include affiliate tags where configured.
              </p>

              <h2 className="text-base font-semibold pt-2">Price History</h2>
              <PriceHistoryChart points={historyQuery.data || []} />

              <h2 className="text-base font-semibold pt-2">Bank &amp; Card Offers</h2>
              <p className="text-xs text-stone-600 dark:text-stone-400">
                Conditional offers are shown only when verified from store listings and are never included in historical price baselines.
              </p>
            </div>
          </section>
        )}

        {route.view === "deals" && (
          <section>
            <h1 className="text-xl font-semibold mb-4">Top Verified Catalog Deals</h1>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
              {(topDealsQuery.data || []).map((d, idx) => (
                <div key={idx} className="rounded-lg border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 p-4 text-sm">
                  <div className="font-medium line-clamp-2">{String(d.product_title || d.title || "Deal")}</div>
                  <div className="mt-2 font-semibold">₹{Number(d.current_price || d.price || 0).toLocaleString("en-IN")}</div>
                  <div className="text-xs text-stone-500 mt-1">{String(d.store_name || d.store_id || "")}</div>
                </div>
              ))}
            </div>
          </section>
        )}

        {route.view === "admin" && (
          <section className="space-y-4">
            <h1 className="text-xl font-semibold">Admin — Store Health &amp; Domain Pause</h1>
            <div className="flex gap-2 max-w-md">
              <input
                type="password"
                value={adminKey}
                onChange={(e) => setAdminKey(e.target.value)}
                placeholder="Enter X-Admin-Key"
                className="flex-1 px-3 py-2 rounded border border-stone-300 dark:border-stone-700 bg-white dark:bg-stone-900 text-sm"
              />
            </div>
            {adminQuery.isError && <p className="text-sm text-red-700">Unauthorized or invalid admin key.</p>}
            {adminQuery.data?.domain_pause && (
              <div className="rounded-lg border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 p-4 space-y-2">
                {Object.entries(adminQuery.data.domain_pause).map(([domain, info]) => (
                  <div key={domain} className="flex items-center justify-between text-sm border-b border-stone-100 dark:border-stone-800 pb-2">
                    <span>{domain} — <strong>{info.status}</strong></span>
                    <button
                      type="button"
                      onClick={async () => {
                        await toggleDomainPause(domain, info.status !== "PAUSED", adminKey);
                        adminQuery.refetch();
                      }}
                      className="px-3 py-1 rounded border border-stone-300 dark:border-stone-700 text-xs"
                    >
                      {info.status === "PAUSED" ? "Resume" : "Pause"}
                    </button>
                  </div>
                ))}
              </div>
            )}
          </section>
        )}
      </main>
    </div>
  );
};

export const App: React.FC = () => (
  <QueryClientProvider client={queryClient}>
    <DealFinderShell />
  </QueryClientProvider>
);

export default App;
