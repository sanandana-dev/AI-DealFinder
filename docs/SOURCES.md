# DealFinder Data Sources & Compliance Matrix

This document records the source tier, `robots.txt`/ToS notes, and approval status for each supported Indian ecommerce retailer.

| Store | Primary Tier | Fallback Tier | `robots.txt` & Compliance Notes | Approval / Credentials Needed |
|---|---|---|---|---|
| **Amazon.in** | **Tier 1** (`AmazonPAAPIAdapter`) | **Tier 3** Playwright (permitted PDPs) / **Tier 4** Browser Use (collapsed bank offers) | `robots.txt` disallows `/dp/product-availability/`, `/dp/rate-this-item/`, filtered `/s?k=*&rh=n*p_*`. Plain `httpx` receives `503`. | Sign up for **Amazon Associates India** & obtain PA-API / Creators API keys (`AMAZON_ASSOCIATE_TAG`, access/secret keys). |
| **Flipkart** | **Tier 1** (`FlipkartAffiliateAdapter`) | **Tier 2** `httpx` + JSON-LD / **Tier 3** Playwright (PDP offers) | `robots.txt` allows standard crawling; search HTML serves JSON-LD (`147KB+`). | Apply for **Flipkart Affiliate Program** (`FLIPKART_AFFILIATE_ID`, token). |
| **Croma** | **Tier 2** `httpx` + JSON-LD/CSS | **Tier 3** Playwright (offer modals) | `robots.txt` disallows `/list/`, `*?sort=*`. Search HTML (`423KB+`) includes JSON-LD. | Optional: Cuelinks / Admitad feed approval. |
| **Tata CLiQ** | **Tier 1** Affiliate Feed (`AffiliateNetworkFeedAdapter`) | **Tier 2/3** on allowed `/p-` PDPs only | **`robots.txt` explicitly disallows `/search/`** (`Disallow: /search/`). Never crawl `/search/`. | Sign up for **Cuelinks / Admitad** Tata CLiQ product feed. |
| **Reliance Digital** | **Tier 1** Affiliate Feed | **Tier 3** Playwright (if unblocked) | Plain `httpx` returns `403` WAF block. Auto-paused on `403`. | Sign up for **Cuelinks / Admitad** Reliance Digital feed. |
| **Snapdeal** | **Tier 2** `httpx` + JSON-LD/CSS | **Tier 1** Affiliate Feed | `robots.txt` disallows `/purchaseComplete*`, `/partners/`, `*?aff_id=`. Search HTML (`236KB+`) works via `httpx`. | Optional: vCommission / Admitad feed. |
| **DesiDime** | **Lead Source Only** (`deal_feed.py`) | N/A | **Never used as a price source.** Extracts product leads only and resolves to merchant Tier 1/2/3 sources. | None (public feed; auto-pauses on `403`). |
