import type { FetchStrategy } from "./types.js";

export interface FetchRequestOptions {
  strategy: FetchStrategy;
  timeoutMs?: number;
  settleDelayMs?: number;
  readySelector?: string;
}

export interface FetchHtmlResult {
  html: string | null;
  status: number | null;
  finalUrl: string;
  timedOut?: boolean;
  errorMessage?: string | null;
}

export interface Fetcher {
  fetchHtml(url: string, options: FetchRequestOptions): Promise<FetchHtmlResult>;
}
