import { looksBlocked, type Fetcher, type FetchHtmlResult, type FetchRequestOptions } from "@dealfinder/engine";
import { NativeHttpFetcher } from "./nativeHttpFetcher";
import { WebViewFetcher } from "./webViewFetcher";

export class HybridDeviceFetcher implements Fetcher {
  private readonly nativeFetcher = new NativeHttpFetcher();
  private readonly webViewFetcher = new WebViewFetcher();

  async fetchHtml(url: string, options: FetchRequestOptions): Promise<FetchHtmlResult> {
    if (options.strategy === "native") {
      return this.nativeFetcher.fetchHtml(url, options);
    }
    if (options.strategy === "webview") {
      return this.webViewFetcher.fetchHtml(url, options);
    }
    if (options.strategy === "native_then_webview") {
      const first = await this.nativeFetcher.fetchHtml(url, options);
      if (first.html && first.status === 200 && !looksBlocked(first.html) && first.html.length > 2000) {
        return first;
      }
      return this.webViewFetcher.fetchHtml(url, options);
    }
    return {
      html: null,
      status: null,
      finalUrl: url,
      errorMessage: `Strategy ${options.strategy} does not fetch HTML`,
    };
  }
}
