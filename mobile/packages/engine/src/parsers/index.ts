import type { RawOffer, RetailerParserConfig } from "../types.js";
import { parseAjioSearchHtml } from "./ajio.js";
import { parseAmazonSearchHtml } from "./amazonIn.js";
import { parseCromaSearchHtml } from "./croma.js";
import { parseFlipkartSearchHtml } from "./flipkart.js";
import { parseMyntraSearchHtml } from "./myntra.js";
import { parseRelianceDigitalSearchHtml } from "./relianceDigital.js";
import { parseSnapdealSearchHtml } from "./snapdeal.js";
import { parseTatacliqSearchHtml } from "./tatacliq.js";

export {
  parseAmazonSearchHtml,
  parseFlipkartSearchHtml,
  parseCromaSearchHtml,
  parseTatacliqSearchHtml,
  parseRelianceDigitalSearchHtml,
  parseSnapdealSearchHtml,
  parseAjioSearchHtml,
  parseMyntraSearchHtml,
};

export function parseRetailerHtml(
  storeId: string,
  html: string,
  maxResults = 8,
  config?: RetailerParserConfig
): RawOffer[] {
  switch (storeId) {
    case "amazon_in":
      return parseAmazonSearchHtml(html, maxResults, config);
    case "flipkart":
      return parseFlipkartSearchHtml(html, maxResults, config);
    case "croma":
      return parseCromaSearchHtml(html, maxResults, config);
    case "tatacliq":
      return parseTatacliqSearchHtml(html, maxResults, config);
    case "reliance_digital":
      return parseRelianceDigitalSearchHtml(html, maxResults, config);
    case "snapdeal":
      return parseSnapdealSearchHtml(html, maxResults, config);
    case "ajio":
      return parseAjioSearchHtml(html, maxResults, config);
    case "myntra":
      return parseMyntraSearchHtml(html, maxResults, config);
    default:
      return [];
  }
}
