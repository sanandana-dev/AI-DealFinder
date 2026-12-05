"""
Tier 4 Browser Use Agent Runner (Isolated Worker Only).

Design guarantees:
- Structured output via Pydantic schemas (`ExtractedOfferOutput`, `SelectorRepairProposal`).
- Strict `allowed_domains`, `max_steps`, and hard wall-clock timeout.
- Captures action traces + token/cost accounting.
- Validates extracted prices against captured page DOM/text before returning:
  LLM output is untrusted input and is rejected if the price string does not
  appear in page evidence.
- Selector repair writes proposals for human review; never edits production selectors.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Callable, Coroutine, List, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from ..config import settings
from .metrics import worker_metrics


class ExtractedBankOffer(BaseModel):
    bank: str
    card_type: str = "credit"
    terms_text: str
    discount_value: Optional[float] = None


class ExtractedOfferOutput(BaseModel):
    title: str
    price_text: str
    price_inr: float
    mrp_inr: Optional[float] = None
    seller_name: Optional[str] = None
    in_stock: bool = True
    bank_offers: List[ExtractedBankOffer] = Field(default_factory=list)


class SelectorRepairProposal(BaseModel):
    store_id: str
    proposed_card_selector: str
    proposed_title_selector: str
    proposed_price_selector: str
    reason: str
    requires_human_review: bool = True


class AgentRunResult(BaseModel):
    status: str  # ok | rejected_unverified | domain_disallowed | timeout | blocked | error
    output: Optional[ExtractedOfferOutput] = None
    steps_taken: int = 0
    estimated_cost_usd: float = 0.0
    action_trace: List[str] = Field(default_factory=list)
    error: Optional[str] = None


def validate_agent_output_against_dom(output: ExtractedOfferOutput, dom_text: str) -> bool:
    """
    Cross-check LLM-extracted price against captured page text/DOM.
    Rejects hallucinated prices that do not appear in the actual page evidence.
    """
    if output.price_inr <= 0 or not dom_text:
        return False

    digits_target = str(int(round(output.price_inr)))
    normalized_dom = re.sub(r"[,\s]", "", dom_text)
    if digits_target in normalized_dom:
        return True

    raw_price_digits = re.sub(r"[^\d]", "", output.price_text or "")
    if raw_price_digits and raw_price_digits in normalized_dom:
        return True

    return False


AgentExecutorFn = Callable[[str, str, int], Coroutine[Any, Any, tuple[ExtractedOfferOutput, str, int, List[str], float]]]


class BrowserAgentRunner:
    """Wrapper around `browser-use` (or an injected fake executor for offline tests)."""

    def __init__(
        self,
        *,
        allowed_domains: List[str],
        max_steps: int = settings.browser_use_max_steps,
        timeout_seconds: float = settings.browser_use_timeout_seconds,
        executor: Optional[AgentExecutorFn] = None,
    ) -> None:
        self.allowed_domains = [d.lower().removeprefix("www.") for d in allowed_domains]
        self.max_steps = max_steps
        self.timeout_seconds = timeout_seconds
        self._executor = executor

    def is_domain_allowed(self, url: str) -> bool:
        host = urlparse(url).netloc.lower().removeprefix("www.")
        return any(host == d or host.endswith("." + d) for d in self.allowed_domains)

    async def run_extraction(self, url: str, goal: str) -> AgentRunResult:
        if not self.is_domain_allowed(url):
            return AgentRunResult(status="domain_disallowed", error=f"Domain not in allowed_domains: {url}")

        if self._executor is None:
            return AgentRunResult(
                status="error",
                error=f"No live LLM executor configured (llm_provider={settings.llm_provider})",
            )

        try:
            output, dom_text, steps, trace, cost_usd = await asyncio.wait_for(
                self._executor(url, goal, self.max_steps),
                timeout=self.timeout_seconds,
            )
        except asyncio.TimeoutError:
            return AgentRunResult(status="timeout", error=f"Exceeded {self.timeout_seconds}s timeout")
        except Exception as exc:
            return AgentRunResult(status="error", error=str(exc))

        worker_metrics.browser_use_steps += steps
        worker_metrics.browser_use_estimated_cost_usd += cost_usd

        if not validate_agent_output_against_dom(output, dom_text):
            return AgentRunResult(
                status="rejected_unverified",
                steps_taken=steps,
                estimated_cost_usd=cost_usd,
                action_trace=trace,
                error="Extracted price not found in captured page DOM evidence",
            )

        return AgentRunResult(
            status="ok",
            output=output,
            steps_taken=steps,
            estimated_cost_usd=cost_usd,
            action_trace=trace,
        )
