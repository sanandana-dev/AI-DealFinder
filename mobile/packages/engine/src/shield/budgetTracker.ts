import type { KeyValueStorage } from "./storage.js";
import { MemoryStorage } from "./storage.js";

export interface DailyBudgetOptions {
  maxPerDay?: number; // default 150
  storage?: KeyValueStorage;
  storageKey?: string;
  now?: () => number;
}

interface BudgetRecord {
  date: string;
  count: number;
}

export class DailyRequestBudget {
  private readonly maxPerDay: number;
  private readonly storage: KeyValueStorage;
  private readonly storageKey: string;
  private readonly now: () => number;
  private record: BudgetRecord | null = null;

  constructor(options: DailyBudgetOptions = {}) {
    this.maxPerDay = options.maxPerDay ?? 150;
    this.storage = options.storage ?? new MemoryStorage();
    this.storageKey = options.storageKey ?? "dealfinder_daily_budget_v1";
    this.now = options.now ?? (() => Date.now());
  }

  private todayKey(): string {
    return new Date(this.now()).toISOString().slice(0, 10);
  }

  private async load(): Promise<BudgetRecord> {
    const today = this.todayKey();
    if (this.record && this.record.date === today) {
      return this.record;
    }
    try {
      const raw = await this.storage.getItem(this.storageKey);
      if (raw) {
        const parsed = JSON.parse(raw) as BudgetRecord;
        if (parsed && parsed.date === today && typeof parsed.count === "number") {
          this.record = parsed;
          return parsed;
        }
      }
    } catch {
      // ignore
    }
    this.record = { date: today, count: 0 };
    return this.record;
  }

  async remaining(): Promise<number> {
    const rec = await this.load();
    return Math.max(0, this.maxPerDay - rec.count);
  }

  async tryConsume(units = 1): Promise<boolean> {
    const rec = await this.load();
    if (rec.count + units > this.maxPerDay) {
      return false;
    }
    rec.count += units;
    try {
      await this.storage.setItem(this.storageKey, JSON.stringify(rec));
    } catch {
      // ignore
    }
    return true;
  }

  async reset(): Promise<void> {
    this.record = { date: this.todayKey(), count: 0 };
    await this.storage.removeItem(this.storageKey);
  }
}
