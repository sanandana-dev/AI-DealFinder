export interface TokenBucketOptions {
  baseIntervalMs?: number; // default 2500ms
  jitterRatio?: number;    // default 0.2 (+-20%)
  maxQueueDepth?: number;  // default 5
  maxWaitMs?: number;      // default 6000ms
  now?: () => number;
  sleep?: (ms: number) => Promise<void>;
  random?: () => number;
}

export class ThrottledError extends Error {
  constructor(retailer: string, reason: string) {
    super(`Retailer ${retailer} throttled: ${reason}`);
    this.name = "ThrottledError";
  }
}

interface RetailerBucketState {
  nextAvailableAt: number;
  queuedCount: number;
  tail: Promise<void>;
}

export class PerRetailerTokenBucket {
  private readonly baseIntervalMs: number;
  private readonly jitterRatio: number;
  private readonly maxQueueDepth: number;
  private readonly maxWaitMs: number;
  private readonly now: () => number;
  private readonly sleep: (ms: number) => Promise<void>;
  private readonly random: () => number;
  private readonly buckets = new Map<string, RetailerBucketState>();

  constructor(options: TokenBucketOptions = {}) {
    this.baseIntervalMs = options.baseIntervalMs ?? 2500;
    this.jitterRatio = options.jitterRatio ?? 0.2;
    this.maxQueueDepth = options.maxQueueDepth ?? 5;
    this.maxWaitMs = options.maxWaitMs ?? 6000;
    this.now = options.now ?? (() => Date.now());
    this.sleep = options.sleep ?? ((ms) => new Promise((res) => setTimeout(res, ms)));
    this.random = options.random ?? (() => Math.random());
  }

  private getBucket(retailer: string): RetailerBucketState {
    let b = this.buckets.get(retailer);
    if (!b) {
      b = { nextAvailableAt: 0, queuedCount: 0, tail: Promise.resolve() };
      this.buckets.set(retailer, b);
    }
    return b;
  }

  private nextSpacingMs(): number {
    const jitter = (this.random() * 2 - 1) * this.jitterRatio;
    return Math.max(0, Math.round(this.baseIntervalMs * (1 + jitter)));
  }

  async acquire(retailer: string): Promise<void> {
    const b = this.getBucket(retailer);
    if (b.queuedCount >= this.maxQueueDepth) {
      throw new ThrottledError(retailer, `queue depth ${this.maxQueueDepth} exceeded`);
    }

    const currentNow = this.now();
    const estimatedStart = Math.max(currentNow, b.nextAvailableAt);
    const estimatedWait = estimatedStart - currentNow;
    if (estimatedWait > this.maxWaitMs) {
      throw new ThrottledError(retailer, `estimated wait ${estimatedWait}ms > ${this.maxWaitMs}ms`);
    }

    b.queuedCount += 1;
    const prevTail = b.tail;
    let releaseTail!: () => void;
    b.tail = new Promise<void>((res) => {
      releaseTail = res;
    });

    try {
      await prevTail;
      const nowAfterQueue = this.now();
      const waitMs = Math.max(0, b.nextAvailableAt - nowAfterQueue);
      if (waitMs > this.maxWaitMs) {
        throw new ThrottledError(retailer, `wait ${waitMs}ms exceeded max ${this.maxWaitMs}ms`);
      }
      if (waitMs > 0) {
        await this.sleep(waitMs);
      }
      b.nextAvailableAt = this.now() + this.nextSpacingMs();
    } finally {
      b.queuedCount = Math.max(0, b.queuedCount - 1);
      releaseTail();
    }
  }
}
