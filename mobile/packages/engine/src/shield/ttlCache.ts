import type { KeyValueStorage } from "./storage.js";
import { MemoryStorage } from "./storage.js";

export interface CachedEntry<T> {
  key: string;
  value: T;
  storedAt: number;
}

export interface CacheLookupResult<T> {
  value: T;
  storedAt: number;
  isStale: boolean;
}

export interface TtlCacheOptions {
  freshTtlMs?: number;   // default 15 min
  staleTtlMs?: number;   // default 24 h
  maxEntries?: number;   // default 100
  storage?: KeyValueStorage;
  storageKey?: string;
  now?: () => number;
}

export class PersistentTtlCache<T> {
  private readonly freshTtlMs: number;
  private readonly staleTtlMs: number;
  private readonly maxEntries: number;
  private readonly storage: KeyValueStorage;
  private readonly storageKey: string;
  private readonly now: () => number;
  private entries = new Map<string, CachedEntry<T>>();
  private loaded = false;

  constructor(options: TtlCacheOptions = {}) {
    this.freshTtlMs = options.freshTtlMs ?? 15 * 60_000;
    this.staleTtlMs = options.staleTtlMs ?? 24 * 60 * 60_000;
    this.maxEntries = options.maxEntries ?? 100;
    this.storage = options.storage ?? new MemoryStorage();
    this.storageKey = options.storageKey ?? "dealfinder_search_cache_v1";
    this.now = options.now ?? (() => Date.now());
  }

  async init(): Promise<void> {
    if (this.loaded) return;
    try {
      const raw = await this.storage.getItem(this.storageKey);
      if (raw) {
        const arr = JSON.parse(raw) as CachedEntry<T>[];
        if (Array.isArray(arr)) {
          for (const item of arr) {
            if (item && item.key) this.entries.set(item.key, item);
          }
        }
      }
    } catch {
      // ignore corrupt cache
    }
    this.loaded = true;
  }

  private async persist(): Promise<void> {
    try {
      await this.storage.setItem(this.storageKey, JSON.stringify([...this.entries.values()]));
    } catch {
      // ignore storage write errors
    }
  }

  async get(key: string): Promise<CacheLookupResult<T> | null> {
    await this.init();
    const entry = this.entries.get(key);
    if (!entry) return null;

    const age = this.now() - entry.storedAt;
    if (age > this.staleTtlMs) {
      this.entries.delete(key);
      await this.persist();
      return null;
    }

    // Refresh LRU order
    this.entries.delete(key);
    this.entries.set(key, entry);

    return {
      value: entry.value,
      storedAt: entry.storedAt,
      isStale: age > this.freshTtlMs,
    };
  }

  async set(key: string, value: T): Promise<void> {
    await this.init();
    if (this.entries.has(key)) {
      this.entries.delete(key);
    } else if (this.entries.size >= this.maxEntries) {
      const oldestKey = this.entries.keys().next().value;
      if (oldestKey !== undefined) this.entries.delete(oldestKey);
    }

    this.entries.set(key, { key, value, storedAt: this.now() });
    await this.persist();
  }

  async clear(): Promise<void> {
    this.entries.clear();
    this.loaded = true;
    await this.storage.removeItem(this.storageKey);
  }

  size(): number {
    return this.entries.size;
  }
}
