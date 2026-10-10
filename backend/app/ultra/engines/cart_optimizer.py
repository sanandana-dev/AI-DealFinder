"""
Engine 5 - ULTRA Cart Optimizer.

Deterministically solves a 0/1 knapsack over the buyer's candidate items using
verified cost pictures so the chosen bundle respects the target budget while
maximising total value (count then score). Pure integer DP - no AI.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from . import cost_intelligence
from .. import store

_MONEY_SCALE = 100.0


def _to_cents(value: Optional[float]) -> int:
    if value is None:
        return 0
    return int(round(float(value) * _MONEY_SCALE))


def _cost_of(item: Dict[str, Any], costs_row: Optional[Dict[str, Any]]) -> float:
    listed = item.get("listed_price")
    if listed is None:
        listed = item.get("price")
    cost = cost_intelligence.cost_picture(listed, costs_row)
    return cost.get("upfront_payable") if cost.get("upfront_payable") is not None else (
        float(listed) if listed is not None else 0.0
    )


def _value_of(item: Dict[str, Any]) -> float:
    score = item.get("score")
    if score is None:
        score = item.get("deal_score")
    try:
        return float(score) if score is not None else 50.0
    except (TypeError, ValueError):
        return 50.0


def optimize_cart(
    items: List[Dict[str, Any]],
    target_budget: Optional[float] = None,
    strategy: str = "balanced",
) -> Dict[str, Any]:
    """
    `items`: list of dicts with keys (product_id, offer_id, quantity=1,
             listed_price/price, score/deal_score, min_spec_requirements).
    Returns chosen items (cost pictures attached), excluded items and totals.
    """
    normalized: List[Dict[str, Any]] = []
    for idx, item in enumerate(items):
        offer_id = item.get("offer_id") or item.get("source_offer_id")
        costs_row = store.get_offer_costs(offer_id) if offer_id else None
        cost = _cost_of(item, costs_row)
        normalized.append({
            "index": idx,
            "product_id": item.get("product_id") or item.get("source_product_id"),
            "source_product_id": item.get("source_product_id"),
            "name": item.get("name"),
            "offer_id": offer_id,
            "quantity": int(item.get("quantity") or 1),
            "listed_price": cost_intelligence.cost_picture(
                item.get("listed_price") or item.get("price"), costs_row
            ).get("listed_price"),
            "upfront_payable": round(cost, 2),
            "effective_cost": (
                cost_intelligence.cost_picture(
                    item.get("listed_price") or item.get("price"), costs_row
                ).get("potential_effective_cost")
            ),
            "value": _value_of(item),
            "cost_picture": cost_intelligence.cost_picture(
                item.get("listed_price") or item.get("price"), costs_row
            ),
            "min_spec_requirements": item.get("min_spec_requirements") or {},
            "score": _value_of(item),
        })

    base_summary = _summarize(normalized, normalized)
    if target_budget is None or target_budget <= 0 or not normalized:
        return {
            "target_budget": target_budget,
            "strategy": strategy,
            "chosen_items": _decorate(normalized),
            "excluded_items": [],
            "total_upfront_payable": base_summary["upfront"],
            "potential_effective_cost": base_summary["effective"],
            "savings_vs_listed": round(
                base_summary["listed"] - base_summary["upfront"], 2),
            "budget_utilization": _utilization(
                base_summary["upfront"], target_budget),
            "remaining_budget": _remaining(base_summary["upfront"], target_budget),
            "optimization_notes": (
                ["All candidate items fit the target budget."]
                if target_budget and base_summary["upfront"] <= target_budget
                else []),
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    chosen_idxs, total_cents = _solve_knapsack(normalized, target_budget, strategy)

    chosen_set = set(chosen_idxs)
    chosen = [n for n in normalized if n["index"] in chosen_set]
    excluded = [n for n in normalized if n["index"] not in chosen_set]

    summary = _summarize(chosen, normalized)
    notes = []
    if excluded:
        over0 = sum(1 for e in excluded if e["upfront_payable"] <= target_budget)
        if over0:
            notes.append(
                "Some affordable items were excluded because including them "
                "would push the bundle over the preferred budget while higher "
                "value items were selected instead."
            )
        else:
            notes.append(
                "Every excluded item individually exceeds the remaining budget "
                "after the chosen bundle was packed."
            )
    notes.append(
        f"Strategy: {strategy}. Prioritised total value within the "
        f"₹{target_budget:,.0f} cap."
    )

    return {
        "target_budget": target_budget,
        "strategy": strategy,
        "chosen_items": _decorate(chosen),
        "excluded_items": _decorate(excluded),
        "total_upfront_payable": summary["upfront"],
        "potential_effective_cost": summary["effective"],
        "savings_vs_listed": round(summary["listed"] - summary["upfront"], 2),
        "budget_utilization": _utilization(summary["upfront"], target_budget),
        "remaining_budget": _remaining(summary["upfront"], target_budget),
        "packing_count": len(chosen),
        "spent_cents": total_cents,
        "optimization_notes": notes,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def _solve_knapsack(
    items: List[Dict[str, Any]], capacity: float, strategy: str
) -> tuple[List[int], int]:
    """0/1 knapsack with strategy-specific optimization objectives."""
    n = len(items)
    capacity_cents = _to_cents(capacity)
    costs = [_to_cents(i["upfront_payable"]) for i in items]
    values = [i["value"] for i in items]
    scores = [i.get("score", i.get("deal_score", 50.0)) for i in items]

    if strategy == "cheapest_acceptable":
        return _solve_cheapest_acceptable(items, costs, capacity_cents)
    elif strategy == "performance_first":
        return _solve_performance_first(items, costs, scores, capacity_cents)
    else:
        return _solve_balanced(items, costs, values, capacity_cents)


def _solve_balanced(
    items: List[Dict[str, Any]], costs: List[int], values: List[float], capacity_cents: int
) -> tuple[List[int], int]:
    """BEST OVERALL: Maximize item count, then total value (deal score)."""
    n = len(items)
    dp = [(-1, 0) for _ in range(capacity_cents + 1)]
    dp[0] = (0, 0)
    parent = {}
    used_at = {}

    for i in range(n):
        cost_i = costs[i]
        if cost_i <= 0:
            continue
        val_i = values[i]
        new_dp = list(dp)
        for cap in range(capacity_cents, cost_i - 1, -1):
            prev_count, prev_value = dp[cap - cost_i]
            if prev_count == -1:
                continue
            cand_count = prev_count + 1
            cand_value = prev_value + val_i
            cur_count, cur_value = dp[cap]
            better = (
                cand_count > cur_count
                or (cand_count == cur_count and cand_value > cur_value)
            )
            if better:
                new_dp[cap] = (cand_count, cand_value)
                used_at[cap] = i
                parent[cap] = cap - cost_i
        dp = new_dp

    best_cap = max(
        range(capacity_cents + 1),
        key=lambda c: (dp[c][0], dp[c][1], -c),
    )
    if dp[best_cap][0] <= 0:
        return [], 0

    chosen: List[int] = []
    cap = best_cap
    guard = 0
    while cap > 0 and cap in used_at and guard < 10_000:
        i = used_at[cap]
        if i in chosen:
            break
        chosen.append(i)
        cap = parent.get(cap, 0)
        guard += 1
    chosen.sort()
    return chosen, best_cap


def _solve_cheapest_acceptable(
    items: List[Dict[str, Any]], costs: List[int], capacity_cents: int
) -> tuple[List[int], int]:
    """CHEAPEST ACCEPTABLE: Minimize total cost while maximizing item count."""
    n = len(items)
    dp = [(-1, float('inf')) for _ in range(capacity_cents + 1)]
    dp[0] = (0, 0)
    parent = {}
    used_at = {}

    for i in range(n):
        cost_i = costs[i]
        if cost_i <= 0:
            continue
        new_dp = list(dp)
        for cap in range(capacity_cents, cost_i - 1, -1):
            prev_count, prev_cost = dp[cap - cost_i]
            if prev_count == -1:
                continue
            cand_count = prev_count + 1
            cand_cost = prev_cost + cost_i
            cur_count, cur_cost = dp[cap]
            better = (
                cand_count > cur_count
                or (cand_count == cur_count and cand_cost < cur_cost)
            )
            if better:
                new_dp[cap] = (cand_count, cand_cost)
                used_at[cap] = i
                parent[cap] = cap - cost_i
        dp = new_dp

    best_cap = max(
        range(capacity_cents + 1),
        key=lambda c: (dp[c][0], -dp[c][1], -c),
    )
    if dp[best_cap][0] <= 0:
        return [], 0

    chosen: List[int] = []
    cap = best_cap
    guard = 0
    while cap > 0 and cap in used_at and guard < 10_000:
        i = used_at[cap]
        if i in chosen:
            break
        chosen.append(i)
        cap = parent.get(cap, 0)
        guard += 1
    chosen.sort()
    return chosen, best_cap


def _solve_performance_first(
    items: List[Dict[str, Any]], costs: List[int], scores: List[float], capacity_cents: int
) -> tuple[List[int], int]:
    """PERFORMANCE FIRST: Maximize total performance score within budget."""
    n = len(items)
    dp = [(-1, 0.0) for _ in range(capacity_cents + 1)]
    dp[0] = (0, 0.0)
    parent = {}
    used_at = {}

    for i in range(n):
        cost_i = costs[i]
        if cost_i <= 0:
            continue
        score_i = scores[i]
        new_dp = list(dp)
        for cap in range(capacity_cents, cost_i - 1, -1):
            prev_count, prev_score = dp[cap - cost_i]
            if prev_count == -1:
                continue
            cand_count = prev_count + 1
            cand_score = prev_score + score_i
            cur_count, cur_score = dp[cap]
            better = (
                cand_score > cur_score
                or (abs(cand_score - cur_score) < 0.001 and cand_count > cur_count)
            )
            if better:
                new_dp[cap] = (cand_count, cand_score)
                used_at[cap] = i
                parent[cap] = cap - cost_i
        dp = new_dp

    best_cap = max(
        range(capacity_cents + 1),
        key=lambda c: (dp[c][1], dp[c][0], -c),
    )
    if dp[best_cap][0] <= 0:
        return [], 0

    chosen: List[int] = []
    cap = best_cap
    guard = 0
    while cap > 0 and cap in used_at and guard < 10_000:
        i = used_at[cap]
        if i in chosen:
            break
        chosen.append(i)
        cap = parent.get(cap, 0)
        guard += 1
    chosen.sort()
    return chosen, best_cap


def _summarize(chosen: List[Dict[str, Any]], all_items: List[Dict[str, Any]]) -> Dict[str, float]:
    upfront = sum(c["upfront_payable"] or 0.0 for c in chosen)
    effective = sum(c["effective_cost"] or c["upfront_payable"] or 0.0 for c in chosen)
    listed = sum(c["listed_price"] or c["upfront_payable"] or 0.0 for c in chosen)
    return {"upfront": round(upfront, 2), "effective": round(effective, 2),
            "listed": round(listed, 2)}


def _decorate(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {
            "product_id": i["product_id"],
            "name": i["name"],
            "offer_id": i["offer_id"],
            "quantity": i["quantity"],
            "listed_price": i["listed_price"],
            "upfront_payable": i["upfront_payable"],
            "potential_effective_cost": i["effective_cost"],
            "cost_picture": i["cost_picture"],
            "score": i["score"],
            "min_spec_requirements": i["min_spec_requirements"],
        }
        for i in items
    ]


def _utilization(spent: float, budget: Optional[float]) -> Optional[float]:
    if not budget or budget <= 0:
        return None
    return round(min(1.0, spent / budget) * 100.0, 1)


def _remaining(spent: float, budget: Optional[float]) -> Optional[float]:
    if not budget or budget <= 0:
        return None
    return round(max(0.0, float(budget) - spent), 2)