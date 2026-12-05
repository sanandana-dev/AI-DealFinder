import type { KeyValueStorage } from "./storage.js";
import { MemoryStorage } from "./storage.js";

export type CircuitState = "CLOSED" | "OPEN" | "HALF_OPEN";

export interface RetailerCircuitSnapshot {
  state: CircuitState;
  failureTimestamps: number[];
  openUntil: number | null;
  lastReason: string | null;
}

export interface CircuitBreakerOptions {
  failureThreshold?: number;     // default 3
  failureWindowMs?: number;      // default 120_000 (120s)
  cooldownMs?: number;           // default 1_200_000 (20m)
  storage?: KeyValueStorage;
  storageKey?: string;
  now?: () => number;
}

export class PerRetailerCircuitBreaker {
  private readonly failureThreshold: number;
  private readonly failureWindowMs: number;
  private readonly cooldownMs: number;
  private readonly storage: KeyValueStorage;
  private readonly storageKey: string;
  private readonly now: () => number;
  private states = new Map<string, RetailerCircuitSnapshot>();
  private loaded = false;

  constructor(options: CircuitBreakerOptions = {}) {
    this.failureThreshold = options.failureThreshold ?? 3;
    this.failureWindowMs = options.failureWindowMs ?? 120_000;
    this.cooldownMs = options.cooldownMs ?? 20 * 60_000;
    this.storage = options.storage ?? new MemoryStorage();
    this.storageKey = options.storageKey ?? "dealfinder_circuit_breaker_v1";
    this.now = options.now ?? (() => Date.now());
  }

  async init(): Promise<void> {
    if (this.loaded) return;
    try {
      const raw = await this.storage.getItem(this.storageKey);
      if (raw) {
        const parsed = JSON.parse(raw) as Record<string, RetailerCircuitSnapshot>;
        for (const [k, v] of Object.entries(parsed)) {
          if (v && typeof v === "object") {
            this.states.set(k, v);
          }
        }
      }
    } catch {
      // ignore corrupt storage
    }
    this.loaded = true;
  }

  private async persist(): Promise<void> {
    try {
      const obj: Record<string, RetailerCircuitSnapshot> = {};
      for (const [k, v] of this.states.entries()) obj[k] = v;
      await this.storage.setItem(this.storageKey, JSON.stringify(obj));
    } catch {
      // ignore storage write errors
    }
  }

  private getSnapshot(retailer: string): RetailerCircuitSnapshot {
    let snap = this.states.get(retailer);
    if (!snap) {
      snap = { state: "CLOSED", failureTimestamps: [], openUntil: null, lastReason: null };
      this.states.set(retailer, snap);
    }
    return snap;
  }

  async allowRequest(retailer: string): Promise<boolean> {
    await this.init();
    const snap = this.getSnapshot(retailer);
    const t = this.now();

    if (snap.state === "OPEN") {
      if (snap.openUntil !== null && t >= snap.openUntil) {
        snap.state = "HALF_OPEN";
        await this.persist();
        return true;
      }
      return false;
    }
    return true;
  }

  async recordSuccess(retailer: string): Promise<void> {
    await this.init();
    const snap = this.getSnapshot(retailer);
    snap.state = "CLOSED";
    snap.failureTimestamps = [];
    snap.openUntil = null;
    snap.lastReason = null;
    await this.persist();
  }

  async recordFailure(retailer: string, reason = "failed"): Promise<CircuitState> {
    await this.init();
    const snap = this.getSnapshot(retailer);
    const t = this.now();
    const cutoff = t - this.failureWindowMs;

    snap.failureTimestamps = snap.failureTimestamps.filter((ts) => ts >= cutoff);
    snap.failureTimestamps.push(t);
    snap.lastReason = reason;

    if (snap.state === "HALF_OPEN" || snap.failureTimestamps.length >= this.failureThreshold) {
      snap.state = "OPEN";
      snap.openUntil = t + this.cooldownMs;
    }

    await this.persist();
    return snap.state;
  }

  async getState(retailer: string): Promise<RetailerCircuitSnapshot> {
    await this.init();
    const snap = this.getSnapshot(retailer);
    const t = this.now();
    if (snap.state === "OPEN" && snap.openUntil !== null && t >= snap.openUntil) {
      snap.state = "HALF_OPEN";
    }
    return { ...snap };
  }
}
