import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import {
  canonicalizeQuery,
  DailyRequestBudget,
  MemoryStorage,
  OnDeviceSearchOrchestrator,
  PerRetailerCircuitBreaker,
  PerRetailerTokenBucket,
  PersistentTtlCache,
  Singleflight,
  ThrottledError,
} from "../src/index.js";
import type { Fetcher, FetchHtmlResult } from "../src/fetcher.js";

const FIXTURES_DIR = resolve(__dirname, "../fixtures");

describe("Phase 2 — On-Device Shield & Search Orchestrator", () => {
  it("enforces token bucket spacing and rejects queue overflow with ThrottledError", async () => {
    let fakeNow = 10_000;
    const sleeps: number[] = [];
    const bucket = new PerRetailerTokenBucket({
      baseIntervalMs: 2500,
      jitterRatio: 0.2,
      maxQueueDepth: 2,
      maxWaitMs: 6000,
      now: () => fakeNow,
      sleep: async (ms) => {
        sleeps.push(ms);
        fakeNow += ms;
      },
      random: () => 0.5, // zero jitter -> exact 2500ms
    });

    await bucket.acquire("amazon_in");
    await bucket.acquire("amazon_in");
    expect(sleeps).toEqual([2500]);

    // Queue depth overflow check (maxQueueDepth=2)
    const slowSleepBucket = new PerRetailerTokenBucket({
      baseIntervalMs: 1000,
      jitterRatio: 0,
      maxQueueDepth: 1,
      maxWaitMs: 6000,
      now: () => fakeNow,
      sleep: () => new Promise(() => {}), // hangs intentionally
    });
    const p1 = slowSleepBucket.acquire("flipkart"); // occupies queue
    const p2 = slowSleepBucket.acquire("flipkart"); // should throw ThrottledError immediately
    await expect(p2).rejects.toThrow(ThrottledError);
    void p1;
  });

  it("trips circuit breaker after 3 failures in 120s, persists state, and recovers via HALF_OPEN", async () => {
    let fakeNow = 1_000_000;
    const sharedStorage = new MemoryStorage();

    const breaker1 = new PerRetailerCircuitBreaker({
      failureThreshold: 3,
      failureWindowMs: 120_000,
      cooldownMs: 20 * 60_000,
      storage: sharedStorage,
      now: () => fakeNow,
    });

    expect(await breaker1.allowRequest("amazon_in")).toBe(true);
    await breaker1.recordFailure("amazon_in", "http_429");
    fakeNow += 10_000;
    await breaker1.recordFailure("amazon_in", "http_403");
    fakeNow += 10_000;
    const state = await breaker1.recordFailure("amazon_in", "captcha");
    expect(state).toBe("OPEN");

    // Simulate app restart with a new instance reading same storage
    const breaker2 = new PerRetailerCircuitBreaker({
      storage: sharedStorage,
      now: () => fakeNow,
    });
    expect(await breaker2.allowRequest("amazon_in")).toBe(false);
    expect(await breaker2.allowRequest("flipkart")).toBe(true);

    // Advance past 20 min cooldown -> HALF_OPEN -> CLOSED on success
    fakeNow += 20 * 60_000 + 1;
    expect(await breaker2.allowRequest("amazon_in")).toBe(true);
    expect((await breaker2.getState("amazon_in")).state).toBe("HALF_OPEN");
    await breaker2.recordSuccess("amazon_in");
    expect((await breaker2.getState("amazon_in")).state).toBe("CLOSED");
  });

  it("caches fresh results (0 fetches) and falls back to stale cache up to 24h", async () => {
    let fakeNow = 5_000_000;
    const cache = new PersistentTtlCache<string>({
      freshTtlMs: 15 * 60_000,
      staleTtlMs: 24 * 60 * 60_000,
      maxEntries: 2,
      now: () => fakeNow,
    });

    await cache.set("k1", "v1");
    await cache.set("k2", "v2");
    await cache.set("k3", "v3"); // evicts k1 (LRU maxEntries=2)
    expect(await cache.get("k1")).toBeNull();

    const fresh = await cache.get("k2");
    expect(fresh?.isStale).toBe(false);

    fakeNow += 20 * 60_000; // 20 min -> stale
    const stale = await cache.get("k2");
    expect(stale?.isStale).toBe(true);

    fakeNow += 24 * 60 * 60_000; // > 24h -> expired
    expect(await cache.get("k2")).toBeNull();
  });

  it("coalesces 50 concurrent identical searches into 1 fetch per retailer and streams progress", async () => {
    const amazonHtml = readFileSync(resolve(FIXTURES_DIR, "amazon_search.html"), "utf-8");
    const flipkartHtml = readFileSync(resolve(FIXTURES_DIR, "flipkart_search.html"), "utf-8");

    let fetchCalls = 0;
    const fetcher: Fetcher = {
      async fetchHtml(url: string): Promise<FetchHtmlResult> {
        fetchCalls++;
        await new Promise((r) => setTimeout(r, 20));
        if (url.includes("amazon.in")) {
          return { html: amazonHtml, status: 200, finalUrl: url };
        }
        if (url.includes("flipkart.com")) {
          return { html: flipkartHtml, status: 200, finalUrl: url };
        }
        return { html: "<html><body></body></html>", status: 200, finalUrl: url };
      },
    };

    const orchestrator = new OnDeviceSearchOrchestrator({
      fetcher,
      rateLimiter: new PerRetailerTokenBucket({ baseIntervalMs: 0, jitterRatio: 0 }),
      singleflight: new Singleflight(),
    });

    let progressEvents = 0;
    const results = await Promise.all(
      Array.from({ length: 50 }, (_, idx) =>
        orchestrator.search("iPhone 15", {
          onProgress: idx === 0 ? () => { progressEvents++; } : undefined,
        })
      )
    );

    // Top 3 retailers (amazon_in, flipkart, croma) => 3 fetches total for all 50 concurrent searches
    expect(fetchCalls).toBe(3);
    expect(progressEvents).toBeGreaterThan(0);
    expect(results[0].canonicalQuery).toBe(canonicalizeQuery("iPhone 15"));

    // Subsequent search hits fresh cache -> 0 additional fetches
    const cached = await orchestrator.search("iPhone 15");
    expect(cached.fromCache).toBe(true);
    expect(fetchCalls).toBe(3);
  });

  it("respects daily soft budget cap", async () => {
    const budget = new DailyRequestBudget({ maxPerDay: 2 });
    expect(await budget.tryConsume(1)).toBe(true);
    expect(await budget.tryConsume(1)).toBe(true);
    expect(await budget.tryConsume(1)).toBe(false);
    expect(await budget.remaining()).toBe(0);
  });
});
