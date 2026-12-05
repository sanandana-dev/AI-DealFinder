import { Capacitor, registerPlugin } from "@capacitor/core";
import type { Fetcher, FetchHtmlResult, FetchRequestOptions } from "@dealfinder/engine";

export interface WebFetchPluginInterface {
  fetchPage(options: {
    url: string;
    settleDelayMs?: number;
    readySelector?: string;
    timeoutMs?: number;
  }): Promise<{
    html: string;
    finalUrl: string;
    httpStatus: number;
  }>;
}

const WebFetchPlugin = registerPlugin<WebFetchPluginInterface>("WebFetch");

export class WebViewFetcher implements Fetcher {
  private queueTail: Promise<void> = Promise.resolve();

  async fetchHtml(url: string, options: FetchRequestOptions): Promise<FetchHtmlResult> {
    if (!Capacitor.isNativePlatform()) {
      return {
        html: null,
        status: null,
        finalUrl: url,
        errorMessage: "WebViewFetcher requires Android native runtime",
      };
    }

    // Serialize WebView fetches: max 1 hidden WebView at a time
    const prev = this.queueTail;
    let release!: () => void;
    this.queueTail = new Promise<void>((res) => {
      release = res;
    });

    await prev;
    try {
      const res = await WebFetchPlugin.fetchPage({
        url,
        settleDelayMs: options.settleDelayMs ?? 1500,
        readySelector: options.readySelector,
        timeoutMs: Math.min(options.timeoutMs ?? 15_000, 15_000),
      });
      return {
        html: res.html || null,
        status: res.httpStatus || 200,
        finalUrl: res.finalUrl || url,
      };
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      const timedOut = msg.toLowerCase().includes("timeout");
      return {
        html: null,
        status: timedOut ? 408 : null,
        finalUrl: url,
        timedOut,
        errorMessage: msg,
      };
    } finally {
      release();
    }
  }
}
