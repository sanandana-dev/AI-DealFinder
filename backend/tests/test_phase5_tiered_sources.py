from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest

import app.adapters.scrapers.base_scraper as base_scraper
import app.orchestrator as orchestrator
from app.adapters.tier1_feeds import AffiliateNetworkFeedAdapter, AmazonPAAPIAdapter, FlipkartAffiliateAdapter
from app.models import ParsedIntent, SearchResponse
from app.workers.browser_agent import (
    BrowserAgentRunner,
    ExtractedOfferOutput,
    SelectorRepairProposal,
    validate_agent_output_against_dom,
)


def test_d2_plain_httpx_honest_transport():
    # Verify curl_cffi TLS impersonation is disabled per D2
    assert base_scraper._CURL_CFFI_AVAILABLE is False


def test_tier1_feed_adapters_and_parsing():
    amz = AmazonPAAPIAdapter()
    flp = FlipkartAffiliateAdapter()
    assert amz.is_configured() is False
    assert flp.is_configured() is False

    net = AffiliateNetworkFeedAdapter("croma", "Croma", feed_url="https://feed.example.com/croma.json")
    assert net.is_configured() is True
    offers = net.parse_feed_payload([
        {
            "sku": "CR123",
            "title": "Sony WH-1000XM5",
            "url": "https://www.croma.com/sony-xm5/p/123",
            "price": 26990,
            "mrp": 34990,
            "seller_name": "Croma Retail",
        },
        {"sku": "BAD", "title": "Missing price", "url": "https://www.croma.com/bad", "price": 0},
    ])
    assert len(offers) == 1
    assert offers[0].sku == "CR123"
    assert offers[0].seller_name == "Croma Retail"
    assert offers[0].raw_price == 26990


@pytest.mark.asyncio
async def test_browser_agent_runner_validation_domain_and_timeout():
    # 1. Domain allowlist check
    runner_disallowed = BrowserAgentRunner(allowed_domains=["amazon.in"])
    res_bad_dom = await runner_disallowed.run_extraction("https://evil.example/page", "get price")
    assert res_bad_dom.status == "domain_disallowed"

    # 2. Fake LLM returning hallucinated price NOT in DOM -> rejected_unverified
    async def hallucinating_agent(url: str, goal: str, max_steps: int):
        out = ExtractedOfferOutput(title="iPhone 16", price_text="₹49,999", price_inr=49999.0)
        dom = "<html><body><h1>iPhone 16</h1><span>₹69,999</span></body></html>"
        return out, dom, 3, ["open", "read"], 0.002

    runner_halluc = BrowserAgentRunner(allowed_domains=["amazon.in"], executor=hallucinating_agent)
    res_rej = await runner_halluc.run_extraction("https://www.amazon.in/dp/B001", "extract price")
    assert res_rej.status == "rejected_unverified"

    # 3. Fake LLM returning verified price present in DOM -> ok
    async def honest_agent(url: str, goal: str, max_steps: int):
        out = ExtractedOfferOutput(title="iPhone 16", price_text="₹69,999", price_inr=69999.0, seller_name="Appario")
        dom = "<html><body><h1>iPhone 16</h1><span>₹69,999</span></body></html>"
        return out, dom, 2, ["open", "read"], 0.001

    runner_ok = BrowserAgentRunner(allowed_domains=["amazon.in"], executor=honest_agent)
    res_ok = await runner_ok.run_extraction("https://www.amazon.in/dp/B001", "extract price")
    assert res_ok.status == "ok"
    assert res_ok.output is not None and res_ok.output.price_inr == 69999.0

    # 4. Timeout enforcement
    async def slow_agent(url: str, goal: str, max_steps: int):
        await asyncio.sleep(1.0)
        return ExtractedOfferOutput(title="x", price_text="100", price_inr=100.0), "100", 1, [], 0.0

    runner_to = BrowserAgentRunner(allowed_domains=["amazon.in"], timeout_seconds=0.05, executor=slow_agent)
    res_to = await runner_to.run_extraction("https://www.amazon.in/dp/B001", "extract")
    assert res_to.status == "timeout"

    # 5. Selector repair proposal requires human review
    prop = SelectorRepairProposal(
        store_id="croma",
        proposed_card_selector="div.new-card",
        proposed_title_selector="h3.title",
        proposed_price_selector="span.price",
        reason="parse rate dropped",
    )
    assert prop.requires_human_review is True


@pytest.mark.asyncio
async def test_run_search_with_fallback_never_uses_ddg_snippet_pricing():
    empty_resp = SearchResponse(
        query="rare-item",
        status="success",
        parsed_intent=ParsedIntent(raw_query="rare-item", clean_query="rare-item"),
        sources_checked=0,
        sources_successful=0,
        total_matches=0,
        results=[],
    )
    with patch.object(orchestrator, "run_search", return_value=empty_resp) as mock_rs:
        res = await orchestrator.run_search_with_fallback("rare-item")
    assert mock_rs.call_count == 1
    assert res.total_matches == 0
