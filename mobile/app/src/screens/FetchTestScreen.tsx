import React, { useState } from "react";
import {
  buildSearchUrl,
  DEFAULT_PARSER_CONFIG,
  looksBlocked,
  parseRetailerHtml,
  type FetchStrategy,
  type RawOffer,
} from "@dealfinder/engine";
import { HybridDeviceFetcher } from "../fetchers/hybridFetcher";

interface RetailerTestReport {
  storeId: string;
  storeName: string;
  strategy: FetchStrategy;
  httpStatus: number | null;
  htmlLength: number;
  blockedDetected: boolean;
  offerCount: number;
  topOffers: RawOffer[];
  elapsedMs: number;
  errorMessage?: string | null;
}

const fetcher = new HybridDeviceFetcher();
const SUGGESTED_QUERIES = ["iPhone 16 128GB", "boAt Rockerz 450", "Samsung 55 inch 4K TV"];

export const FetchTestScreen: React.FC = () => {
  const [query, setQuery] = useState("iPhone 16 128GB");
  const [running, setRunning] = useState(false);
  const [reports, setReports] = useState<RetailerTestReport[]>([]);
  const [copied, setCopied] = useState(false);

  const runFetchTest = async () => {
    const q = query.trim();
    if (!q || running) return;
    setRunning(true);
    setCopied(false);
    setReports([]);

    const retailers = Object.values(DEFAULT_PARSER_CONFIG.retailers)
      .filter((r) => r.enabledByDefault)
      .sort((a, b) => a.priority - b.priority);

    const strategies: FetchStrategy[] = ["native", "webview"];
    const collected: RetailerTestReport[] = [];

    for (const r of retailers) {
      const searchUrl = buildSearchUrl(r, q);
      for (const strat of strategies) {
        const t0 = Date.now();
        const res = await fetcher.fetchHtml(searchUrl, {
          strategy: strat,
          timeoutMs: strat === "webview" ? 15_000 : 12_000,
          settleDelayMs: r.settleDelayMs,
          readySelector: r.readySelector,
        });
        const elapsedMs = Date.now() - t0;
        const html = res.html || "";
        const blocked = looksBlocked(html);
        const parsed = html && !blocked ? parseRetailerHtml(r.storeId, html, 5, r) : [];

        const entry: RetailerTestReport = {
          storeId: r.storeId,
          storeName: r.storeName,
          strategy: strat,
          httpStatus: res.status,
          htmlLength: html.length,
          blockedDetected: blocked,
          offerCount: parsed.length,
          topOffers: parsed.slice(0, 3),
          elapsedMs,
          errorMessage: res.errorMessage,
        };
        collected.push(entry);
        setReports([...collected]);
      }
    }

    setRunning(false);
  };

  const copyReport = async () => {
    const lines = [
      `DealFinder On-Device Fetch Test Report`,
      `Query: ${query}`,
      `Timestamp: ${new Date().toISOString()}`,
      `---`,
      ...reports.map((r) => {
        const top3 = r.topOffers
          .map((o) => `  - ${o.sourceTitle.slice(0, 60)} | ₹${o.rawPrice}`)
          .join("\n");
        return [
          `[${r.storeName} (${r.storeId}) | strategy=${r.strategy}]`,
          `  httpStatus=${r.httpStatus ?? "null"} | htmlLen=${r.htmlLength} | blocked=${r.blockedDetected ? "YES" : "NO"} | offers=${r.offerCount} | elapsed=${r.elapsedMs}ms`,
          r.errorMessage ? `  error=${r.errorMessage}` : null,
          top3 || null,
        ]
          .filter(Boolean)
          .join("\n");
      }),
    ];
    const text = lines.join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#FAF8F5] text-[#1C1B1A] p-4 max-w-2xl mx-auto">
      <header className="mb-4 border-b border-[#E5E0D8] pb-3">
        <h1 className="text-xl font-semibold text-[#1F6F78]">DealFinder — On-Device Fetch Test (GATE)</h1>
        <p className="text-xs text-[#5C5852] mt-1">
          Runs direct from your phone&apos;s IP using native HTTP and hidden Android WebView (no UA spoofing, no proxies).
        </p>
      </header>

      <div className="flex flex-col gap-2 mb-3">
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Enter product query..."
          className="w-full min-h-[44px] px-3 py-2 rounded-lg border border-[#D4CFC7] bg-white text-sm focus:outline-none focus:ring-2 focus:ring-[#1F6F78]"
        />
        <div className="flex flex-wrap gap-2">
          {SUGGESTED_QUERIES.map((sq) => (
            <button
              key={sq}
              type="button"
              onClick={() => setQuery(sq)}
              className="min-h-[36px] px-3 py-1 rounded-full text-xs border border-[#D4CFC7] bg-white hover:bg-[#F0ECE4]"
            >
              {sq}
            </button>
          ))}
        </div>
        <div className="flex gap-2 mt-1">
          <button
            type="button"
            onClick={runFetchTest}
            disabled={running}
            className="flex-1 min-h-[44px] px-4 py-2 rounded-lg bg-[#1F6F78] text-white font-medium text-sm disabled:opacity-60"
          >
            {running ? "Testing retailers..." : "Run Fetch Test"}
          </button>
          <button
            type="button"
            onClick={copyReport}
            disabled={reports.length === 0}
            className="min-h-[44px] px-4 py-2 rounded-lg border border-[#1F6F78] text-[#1F6F78] font-medium text-sm disabled:opacity-40"
          >
            {copied ? "Copied!" : "Copy report"}
          </button>
        </div>
      </div>

      <div className="space-y-3 mt-4" aria-live="polite">
        {reports.map((r, idx) => (
          <div key={`${r.storeId}-${r.strategy}-${idx}`} className="p-3 rounded-lg bg-white border border-[#E5E0D8] shadow-sm">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-sm">
                {r.storeName} <span className="text-xs font-normal text-[#5C5852]">({r.strategy})</span>
              </span>
              <span
                className={`text-xs font-medium px-2 py-0.5 rounded ${
                  r.offerCount > 0 && !r.blockedDetected
                    ? "bg-[#E6F4EE] text-[#2E7D5B]"
                    : r.blockedDetected
                    ? "bg-[#FBEAEA] text-[#B23A3A]"
                    : "bg-[#FEF5E7] text-[#B7791F]"
                }`}
              >
                {r.blockedDetected ? "BLOCKED" : `${r.offerCount} offers`}
              </span>
            </div>
            <div className="text-xs text-[#5C5852] mt-1 grid grid-cols-2 gap-1">
              <span>HTTP: {r.httpStatus ?? "null"}</span>
              <span>HTML len: {r.htmlLength.toLocaleString()}</span>
              <span>Blocked marker: {r.blockedDetected ? "Yes" : "No"}</span>
              <span>Elapsed: {r.elapsedMs} ms</span>
            </div>
            {r.errorMessage && <p className="text-xs text-[#B23A3A] mt-1">{r.errorMessage}</p>}
            {r.topOffers.length > 0 && (
              <ul className="mt-2 border-t border-[#F0ECE4] pt-2 space-y-1">
                {r.topOffers.map((o, oIdx) => (
                  <li key={oIdx} className="text-xs flex justify-between gap-2">
                    <span className="truncate">{o.sourceTitle}</span>
                    <span className="font-semibold shrink-0">₹{o.rawPrice.toLocaleString("en-IN")}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        ))}
      </div>
    </div>
  );
};
