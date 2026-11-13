"""
Spec Comparison Engine:
Aligns and compares specifications across products based on category schemas.
Dynamically renormalizes weights across available core specs (Zero Hallucination).
Determines per-row winners only where confidence >= threshold and values differ.
Flags conflicts (differing sources for same product) and excludes them from scoring.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.services.comparison.models import SpecGroupBlock, SpecRowItem, SpecsComparisonBlock

logger = logging.getLogger("dealfinder.comparison.spec_compare")

SCHEMA_FILE = Path(__file__).resolve().parent.parent.parent / "data" / "category_spec_schema.json"


def load_category_schemas() -> Dict[str, Any]:
    if SCHEMA_FILE.exists():
        try:
            with open(SCHEMA_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error("[SPEC_COMPARE] Failed loading category spec schema: %s", e)
    return {}


def parse_numeric_value(val: Any) -> Optional[float]:
    """Safely extracts a numeric float value from a spec string or number."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    m = re.search(r"[-+]?\d*\.?\d+", s)
    if m:
        try:
            return float(m.group(0))
        except ValueError:
            return None
    return None


def get_why_it_matters_text(spec_key: str, direction: str) -> str:
    templates = {
        ("ram", "higher_better"): "More RAM allows smoother multitasking, heavy gaming, and faster app switching.",
        ("storage", "higher_better"): "Larger storage lets you store more apps, 4K videos, and games without running out of space.",
        ("battery_mah", "higher_better"): "Larger battery capacity delivers longer screen-on time between charges.",
        ("battery_hours", "higher_better"): "Longer battery life keeps music playing longer on trips.",
        ("battery_wh", "higher_better"): "Higher Watt-hours provide longer uninterrupted unplugged productivity.",
        ("refresh_rate_hz", "higher_better"): "Higher refresh rate creates visibly smoother animations, scrolling, and gaming responsiveness.",
        ("fast_charging_w", "higher_better"): "Higher wattage dramatically reduces waiting time at the power socket.",
        ("camera_mp", "higher_better"): "Higher resolution camera sensor captures finer detail for cropping and large prints.",
        ("screen_size_inches", "higher_better"): "Bigger screen provides an expansive viewing canvas for media and multitasking.",
        ("screen_size_inches", "lower_better"): "Smaller dimensions improve single-handed pocketability and portability.",
        ("weight_g", "lower_better"): "Lighter weight reduces hand fatigue during prolonged one-handed use.",
        ("weight_kg", "lower_better"): "Lighter chassis makes everyday commuting and travel significantly easier.",
        ("energy_rating_stars", "higher_better"): "Higher star rating uses less electricity, saving thousands on power bills over time.",
        ("anc", "higher_better"): "Active noise cancellation blocks background chatter, flight drone, and traffic noise.",
    }
    return templates.get((spec_key, direction), f"A superior {spec_key.replace('_', ' ')} improves overall performance and capability.")


def compare_product_specs(
    products: List[Dict[str, Any]],
    category: str = "generic",
    confidence_threshold: float = 0.60,
) -> Tuple[SpecsComparisonBlock, List[float]]:
    """
    Compares specs of 2 to 4 products according to category schema.
    Returns (SpecsComparisonBlock, spec_scores_0_to_100).
    """
    schemas = load_category_schemas()
    cat_schema = schemas.get(category.lower()) or schemas.get("generic") or {"specs": []}
    schema_specs: List[Dict[str, Any]] = cat_schema.get("specs", [])

    # Also capture extra specs present in any product
    extra_spec_keys = set()
    for p in products:
        for k in p.get("specs", {}).keys():
            extra_spec_keys.add(k)

    known_keys = {s["key"] for s in schema_specs}
    for ek in sorted(extra_spec_keys):
        if ek not in known_keys:
            schema_specs.append({
                "key": ek,
                "display_name": ek.replace("_", " ").title(),
                "unit": None,
                "type": "text",
                "direction": "none",
                "higher_is_better": None,
                "weight": 0.05,
                "importance": "secondary",
                "group": "Additional Details",
            })

    num_products = len(products)
    spec_rows: List[SpecRowItem] = []
    product_core_points = [0.0] * num_products
    product_core_weights = [0.0] * num_products
    product_spec_counts = [0] * num_products

    for spec_def in schema_specs:
        key = spec_def["key"]
        direction = spec_def.get("direction", "none")
        if direction == "none" and spec_def.get("higher_is_better") is True:
            direction = "higher_better"
        elif direction == "none" and spec_def.get("higher_is_better") is False:
            direction = "lower_better"

        importance = spec_def.get("importance", "secondary")
        unit = spec_def.get("unit")
        weight = float(spec_def.get("weight", 0.10))

        values_display: List[Optional[str]] = []
        raw_values: List[Optional[Any]] = []
        numeric_vals: List[Optional[float]] = []
        confidences: List[float] = []
        missing_indices: List[int] = []

        has_any_data = False
        has_conflict = False

        for idx, p in enumerate(products):
            p_specs = p.get("specs", {})
            spec_obj = p_specs.get(key)
            if spec_obj:
                raw_val = spec_obj.get("spec_value")
                conf = float(spec_obj.get("confidence", 0.8))
                val_unit = spec_obj.get("unit") or unit or ""
                num_val = parse_numeric_value(raw_val)

                # Check conflict flag if present on spec_obj
                if spec_obj.get("has_conflict"):
                    has_conflict = True

                values_display.append(f"{raw_val} {val_unit}".strip() if val_unit and not str(raw_val).endswith(val_unit) else str(raw_val))
                raw_values.append(raw_val)
                numeric_vals.append(num_val)
                confidences.append(conf)
                has_any_data = True
            else:
                values_display.append(None)
                raw_values.append(None)
                numeric_vals.append(None)
                confidences.append(0.0)
                missing_indices.append(idx)

        if not has_any_data:
            continue

        # Check difference
        non_none_raw = [v for v in raw_values if v is not None]
        is_diff = len(set(non_none_raw)) > 1

        # Determine winner index
        winner_index = None
        if not has_conflict and direction in ("higher_better", "lower_better"):
            # Only where values are known and confidence >= threshold
            valid_tuples = [
                (i, num) for i, num in enumerate(numeric_vals)
                if num is not None and confidences[i] >= confidence_threshold
            ]
            if len(valid_tuples) >= 2:
                if direction == "higher_better":
                    best_tuple = max(valid_tuples, key=lambda x: x[1])
                else:
                    best_tuple = min(valid_tuples, key=lambda x: x[1])

                best_val = best_tuple[1]
                matches = [i for i, n in valid_tuples if n == best_val]
                if len(matches) == 1:
                    winner_index = matches[0]

        # Scoring points (exclude conflicts)
        if not has_conflict:
            for i in range(num_products):
                if numeric_vals[i] is not None and confidences[i] >= confidence_threshold:
                    product_spec_counts[i] += 1
                    product_core_weights[i] += weight
                    if winner_index == i:
                        product_core_points[i] += weight * 1.0
                    elif winner_index is not None:
                        best_val = numeric_vals[winner_index]
                        cur_val = numeric_vals[i]
                        if best_val and best_val > 0 and cur_val and cur_val > 0:
                            ratio = (cur_val / best_val) if direction == "higher_better" else (best_val / cur_val)
                            product_core_points[i] += weight * max(0.3, min(1.0, ratio))
                        else:
                            product_core_points[i] += weight * 0.5
                    else:
                        product_core_points[i] += weight * 0.8
                elif raw_values[i] is not None:
                    product_spec_counts[i] += 1
                    product_core_weights[i] += weight
                    product_core_points[i] += weight * 0.75

        row_item = SpecRowItem(
            key=key,
            label=spec_def.get("display_name", key),
            group=spec_def.get("group", "General"),
            unit=unit,
            direction=direction,
            importance=importance,
            values=values_display,
            raw_values=raw_values,
            winner_index=winner_index,
            is_difference=is_diff,
            has_conflict=has_conflict,
            missing_indices=missing_indices,
            why_it_matters=get_why_it_matters_text(key, direction) if (is_diff and direction != "none") else None,
        )
        spec_rows.append(row_item)

    # Compute spec score (0-100) per product with weights renormalized over known specs
    total_specs_evaluated = len(spec_rows)
    spec_scores: List[float] = []
    coverages: List[float] = []

    for i in range(num_products):
        w = product_core_weights[i]
        pts = product_core_points[i]
        cov = round((product_spec_counts[i] / max(1, total_specs_evaluated)), 2)
        coverages.append(cov)

        if w > 0:
            sc = (pts / w) * 100.0
            spec_scores.append(round(min(100.0, max(10.0, sc)), 1))
        else:
            spec_scores.append(50.0)

    # Group rows
    groups_map: Dict[str, List[SpecRowItem]] = {}
    for r in spec_rows:
        groups_map.setdefault(r.group, []).append(r)

    groups_list = [
        SpecGroupBlock(group_name=gname, rows=rlist)
        for gname, rlist in groups_map.items()
    ]

    block = SpecsComparisonBlock(
        groups=groups_list,
        rows=spec_rows,
        coverages=coverages,
    )
    return SpecCompareResult(block, spec_scores)


class SpecCompareResult(dict):
    """Container that behaves both as a dict and a 2-tuple (block, spec_scores)."""

    def __init__(self, block: SpecsComparisonBlock, spec_scores: List[float]):
        super().__init__()
        self.block = block
        self.spec_scores = spec_scores

        row_dicts = []
        for r in block.rows:
            rd = r.dict() if hasattr(r, "dict") else dict(r)
            rd["display_name"] = rd.get("label") or rd.get("key")
            row_dicts.append(rd)

        self["block"] = block
        self["spec_block"] = block
        self["spec_scores"] = spec_scores
        self["spec_rows"] = row_dicts
        self["rows"] = block.rows
        self["groups"] = block.groups
        self["total_specs"] = len(block.rows)
        self["spec_coverages"] = [cov * 100.0 for cov in block.coverages]
        self["coverages"] = block.coverages

    def __iter__(self):
        yield self.block
        yield self.spec_scores
