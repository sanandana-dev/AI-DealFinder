import { Capacitor, CapacitorHttp } from "@capacitor/core";
import type { Fetcher, FetchHtmlResult, FetchRequestOptions } from "@dealfinder/engine";

export class NativeHttpFetcher implements Fetcher {
  async fetchHtml(url: string, options: FetchRequestOptions): Promise<FetchHtmlResult> {
    const timeoutMs = options.timeoutMs ?? 12_000;

    if (!Capacitor.isNativePlatform()) {
      // Browser/dev fallback using standard fetch
      const ctrl = new AbortController();
      const tm = setTimeout(() => ctrl.abort(), timeoutMs);
      try {
        const res = await fetch(url, { signal: ctrl.signal });
        const html = await res.text();
        return {
          html,
          status: res.status,
          finalUrl: res.url || url,
        };
      } catch (err) {
        const timedOut = err instanceof Error && err.name === "AbortError";
        return {
          html: null,
          status: timedOut ? 408 : null,
          finalUrl: url,
          timedOut,
          errorMessage: err instanceof Error ? err.message : String(err),
        };
      } finally {
        clearTimeout(tm);
      }
    }

    try {
      const response = await CapacitorHttp.get({
        url,
        connectTimeout: timeoutMs,
        readTimeout: timeoutMs,
        responseType: "text",
      });
      const html = typeof response.data === "string" ? response.data : JSON.stringify(response.data ?? "");
      return {
        html: html || null,
        status: response.status ?? 200,
        finalUrl: response.url || url,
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
    }
  }
}
