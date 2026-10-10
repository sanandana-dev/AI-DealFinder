"""
Context Update Engine for Ask DealFinder.
Maintains structured shopping state across multi-turn interactions.
Classifies follow-ups, resolves product pronouns/ordinals, updates constraints,
and routes to either fast-path session answering or context-inherited re-retrieval.
"""
from __future__ import annotations

import copy
import logging
import re
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from .models import NormalizedProduct, ShoppingRequirements
from .session_manager import AskSession

logger = logging.getLogger("dealfinder.ai.context_updater")


class FollowUpType(str, Enum):
    NEW_SEARCH = "NEW_SEARCH"                                      # Completely different category or new standalone shopping intent
    REQUIREMENT_CHANGE = "SPEC_UPDATE"                             # Updated constraint
    PRODUCT_QUESTION = "PRODUCT_QUESTION"                          # General question about a shortlisted product
    PRODUCT_CAPABILITY_QUESTION = "PRODUCT_CAPABILITY_QUESTION"    # "Can this run heavy AI models locally?", "Is this good for gaming?"
    PRODUCT_SPECIFICATION_QUESTION = "PRODUCT_SPECIFICATION_QUESTION" # "Does it have a dedicated GPU?", "How much RAM does this have?"
    EXPLANATION = "EXPLANATION"                                    # "Why did you recommend this?", "Why did you recommend the first one?"
    COMPARISON = "COMPARISON"                                      # "Compare the first and second one", "Compare these two"
    ALTERNATIVE_REQUEST = "ALTERNATIVE_REQUEST"                    # "Show me another one", "Give me an alternative"
    BRAND_CHANGE = "BRAND_FILTER"                                  # "What about HP?", "Show me only Lenovo"
    BUDGET_CHANGE = "SPEC_UPDATE"                                  # "What if I increase my budget to ₹70,000?", "What if I can spend ₹70,000?"
    PRIORITY_CHANGE = "PRIORITY_CHANGE"                            # "Gaming is more important to me than coding"
    PRODUCT_REFERENCE = "PRODUCT_REFERENCE"                        # "What about the second one?", "What about option 2?"
    BETTER_OPTION = "BETTER_OPTION"                                # "Is there a better one for gaming?"
    CHEAPER_OPTION = "CHEAPER_OPTION"                              # "Show me a cheaper one", "Can I get a cheaper one?"
    SAME_REQUIREMENTS = "SAME_REQUIREMENTS"                        # "Same requirements but HP"
    FIRST_RECOMMENDATION = "FIRST_RECOMMENDATION"                  # "Which one did you recommend first?"
    CHALLENGE_RECOMMENDATION = "CHALLENGE_RECOMMENDATION"          # "Challenge this recommendation", "Can another product beat this?"
    BRAND_FILTER = "BRAND_FILTER"                                  # Backwards compatibility
    SPEC_UPDATE = "SPEC_UPDATE"                                    # Backwards compatibility
    REMOVE_CONSTRAINT = "REMOVE_CONSTRAINT"                        # "Forget the ₹60,000 limit"
    USE_CASE_UPDATE = "USE_CASE_UPDATE"                            # "Actually I need it for college only"


_KNOWN_BRANDS = [
    "Apple", "Lenovo", "HP", "Dell", "Asus", "Acer", "MSI", "Samsung",
    "Sony", "Xiaomi", "Redmi", "Realme", "OnePlus", "Motorola", "Google",
    "LG", "Boat", "Noise", "JBL", "Zebronics", "Boult", "Fire-Boltt",
    "Infinix", "Honor", "Poco", "iQOO", "Nothing", "Vivo", "Oppo",
]


def classify_follow_up(query: str, session: AskSession) -> FollowUpType:
    """
    Classifies user message relative to active conversation state.
    Distinguishes new independent shopping requests from follow-ups,
    and identifies exact informational vs constraint-modifying intents.
    """
    lowered = query.lower().strip()
    current_cat = (session.requirements.product_type or session.requirements.category or "laptop").lower()

    # -------------------------------------------------------------------------
    # 0. DEMONSTRATIVE REFERENCES TO CURRENT CONTEXT (Always Follow-up, NEVER New Search)
    # -------------------------------------------------------------------------
    has_demonstrative = any(w in lowered for w in (
        "this laptop", "the laptop", "this phone", "the phone", "this product",
        "the product", "this device", "this one", "that one", "this model",
        "the first one", "the second one", "the third one", "option 1", "option 2",
        "first option", "second option", "first hp option", "second hp option",
        "the recommendation", "previous product", "previous recommendation"
    )) or lowered.startswith(("is this", "does this", "can this", "how is this", "will this",
                              "is it", "does it", "can it", "how is it", "will it", "could this",
                              "how much ram", "how much storage", "how much battery"))

    # -------------------------------------------------------------------------
    # 1. CATEGORY SWITCH DETECTION (If no demonstrative referring to current item)
    # -------------------------------------------------------------------------
    if not has_demonstrative:
        category_keywords = {
            "laptop": ["phone", "smartphone", "mobile", "tv", "television", "tablet", "smartwatch", "earbuds", "headphones", "shoe", "shoes", "refrigerator", "fridge", "washing machine"],
            "smartphone": ["laptop", "pc", "desktop", "tv", "television", "tablet", "smartwatch", "earbuds", "headphones", "shoe", "shoes", "refrigerator", "fridge", "washing machine"],
            "mobile": ["laptop", "pc", "desktop", "tv", "television", "tablet", "smartwatch", "earbuds", "headphones", "shoe", "shoes", "refrigerator", "fridge", "washing machine"],
            "tv": ["laptop", "phone", "smartphone", "mobile", "tablet", "watch", "smartwatch", "earbuds", "headphones"],
            "tablet": ["laptop", "phone", "smartphone", "tv", "refrigerator"],
        }
        if current_cat in category_keywords:
            for other_cat in category_keywords[current_cat]:
                if re.search(rf"\b{other_cat}s?\b", lowered):
                    return FollowUpType.NEW_SEARCH

        # Standalone purchase/search prefixes without follow-up modifiers
        new_search_prefixes = (
            "i want to buy", "i want a", "i need a", "looking for", "find me",
            "search for", "suggest a", "recommend a", "give me a",
            "i want", "i need", "can you find", "buy a", "buy one",
        )
        for p in new_search_prefixes:
            if lowered.startswith(p):
                if not any(w in lowered for w in ("same", "cheaper", "better", "instead", "what about", "what if", "alternative", "another", "more", "this", "that")):
                    return FollowUpType.NEW_SEARCH

    # -------------------------------------------------------------------------
    # 2. FIRST RECOMMENDATION QUERY
    # -------------------------------------------------------------------------
    if re.search(r"\b(which (?:one )?did you recommend first|what was (?:the|your) first recommendation|first one you recommended)\b", lowered):
        return FollowUpType.FIRST_RECOMMENDATION

    # -------------------------------------------------------------------------
    # 2b. RECOMMENDATION CHALLENGE
    # -------------------------------------------------------------------------
    if re.search(r"\b(challenge (?:this )?recommendation|can (?:another|any) product beat this|challenge recommendation|beat this recommendation)\b", lowered):
        return FollowUpType.CHALLENGE_RECOMMENDATION

    # -------------------------------------------------------------------------
    # 3. EXPLANATION REQUEST
    # -------------------------------------------------------------------------
    if re.search(r"\b(why did you recommend|why this one|why recommend this|why the (?:first|second|top|recommended)|explain (?:this|the|your) recommendation|reason behind this|what are the disadvantages|what am i sacrificing|what do i sacrifice|why not the)\b", lowered):
        return FollowUpType.EXPLANATION

    # -------------------------------------------------------------------------
    # 4. COMPARISON REQUEST
    # -------------------------------------------------------------------------
    if re.search(r"\b(compare|difference between|vs\b|versus|which (?:one )?is better|which (?:one )?should i choose)\b", lowered):
        return FollowUpType.COMPARISON

    # -------------------------------------------------------------------------
    # 5. PRODUCT CAPABILITY QUESTION (Workloads, AI Models, Gaming, Coding, Tasks)
    # -------------------------------------------------------------------------
    if (
        re.search(r"\b(heavy\s*ai\s*models?|ai\s*models?|local\s*models?|run\s*locally|locally|run\s*heavy|machine\s*learning|deep\s*learning|llm|llms)\b", lowered)
        or re.search(r"\b(?:can (?:this|it|i|you)|is (?:this|it|the (?:first|second|option))|will (?:this|it))\s*(?:laptop|phone|one|option)?\s*(?:run|handle|execute|support|play|do)\b", lowered)
        or re.search(r"\b(?:good|decent|suitable|capable|fast enough)\s*(?:for|at)\s*(?:gaming|coding|video editing|engineering|college|development|ai|photo editing)\b", lowered)
        or re.search(r"\b(?:this|the)\s*(?:laptop|phone|device)\s*(?:can|could)\s*run\b", lowered)
    ):
        return FollowUpType.PRODUCT_CAPABILITY_QUESTION

    # -------------------------------------------------------------------------
    # 6. PRODUCT SPECIFICATION QUESTION (Hardware, GPU, RAM, Ports, Display, Battery)
    # -------------------------------------------------------------------------
    if (
        re.search(r"\b(dedicated\s*gpu|graphics\s*card|vram|gpu\b)\b", lowered)
        or re.search(r"\bhow\s*much\s*(?:ram|storage|ssd|memory|battery)\s*(?:does|has|is)\b", lowered)
        or re.search(r"\b(what\s*processor|what\s*cpu|refresh\s*rate|screen\s*hz|display\s*specs?|what\s*ports?|thunderbolt|type-c|hdmi|battery\s*life|warranty)\b", lowered)
        or re.search(r"\bdoes (?:this|it|the (?:first|second|option))\s*(?:laptop|phone|one)?\s*(?:have|come with|include)\b", lowered)
    ):
        return FollowUpType.PRODUCT_SPECIFICATION_QUESTION

    # -------------------------------------------------------------------------
    # 7. ALTERNATIVE REQUEST ("Show me another one", "Give me an alternative")
    # -------------------------------------------------------------------------
    if re.search(r"\b(show me another (?:one|option)|give me an alternative|find an alternative|another option|different option|can you find something else)\b", lowered):
        return FollowUpType.ALTERNATIVE_REQUEST

    # -------------------------------------------------------------------------
    # 8. SAME REQUIREMENTS FOLLOW-UP ("Same requirements but HP", "Same but with HP")
    # -------------------------------------------------------------------------
    if re.search(r"\b(same requirements?|same specs?|same but|same with)\b", lowered):
        return FollowUpType.SAME_REQUIREMENTS

    # -------------------------------------------------------------------------
    # 9. CHEAPER OPTION REQUEST ("Show me a cheaper one", "Can I get a cheaper one?")
    # -------------------------------------------------------------------------
    if re.search(r"\b(cheaper (?:one|option|laptop|phone|alternative)|cheapest|find something cheaper|show me (?:a )?cheaper|can (?:i|you) (?:get|find) (?:something|one|a) cheaper)\b", lowered):
        return FollowUpType.CHEAPER_OPTION

    # -------------------------------------------------------------------------
    # 10. BETTER OPTION REQUEST ("Is there a better one for gaming?", "Better option for gaming")
    # -------------------------------------------------------------------------
    if re.search(r"\b(is there a better (?:one|option|laptop|phone)|better (?:one|option) for)\b", lowered):
        return FollowUpType.BETTER_OPTION

    # -------------------------------------------------------------------------
    # 11. PRIORITY CHANGE REQUEST ("Gaming is more important to me than coding")
    # -------------------------------------------------------------------------
    if re.search(r"\b(?:more important(?: to me)?(?: than)?|priority|higher priority|highest priority|prefer (?:gaming|coding|battery|camera)|better at|focus on)\b", lowered):
        return FollowUpType.PRIORITY_CHANGE

    # -------------------------------------------------------------------------
    # 12. PRODUCT REFERENCE ("What about the second one?", "Tell me about option 2")
    # -------------------------------------------------------------------------
    if re.search(r"\b(?:what about the (?:first|second|third|1st|2nd|3rd|other) (?:one|option)|tell me about the (?:first|second|third|1st|2nd|3rd|one|option)|is the (?:first|second|third|1st|2nd|3rd)\s*(?:one|option)?\s*good)\b", lowered):
        return FollowUpType.PRODUCT_QUESTION

    # -------------------------------------------------------------------------
    # 13. REMOVE CONSTRAINT REQUEST
    # -------------------------------------------------------------------------
    if re.search(r"\b(forget the|remove budget|no budget limit|without budget limit|ignore budget|no price limit)\b", lowered):
        return FollowUpType.REMOVE_CONSTRAINT

    # -------------------------------------------------------------------------
    # 14. BUDGET / SPEC UPDATE ("What if I increase my budget to ₹70,000?", "What if I can spend ₹70,000?")
    # -------------------------------------------------------------------------
    if re.search(r"\b(actually\s*(?:make\s*it)?|what if (?:my )?budget is|what if i (?:can )?(?:spend|increase(?: my)? budget to)|increase(?: my)? budget to|change(?: my)? budget to|budget is now|under\s*₹?\s*\d+|\b\d+\s*gb\s*ram\b|\b\d+\s*(?:gb|tb)\s*(?:ssd|hdd|storage)\b|color|black|white|blue|red)\b", lowered):
        return FollowUpType.SPEC_UPDATE

    # -------------------------------------------------------------------------
    # 15. BRAND FILTER REQUEST ("What about HP?", "What about Samsung?")
    # -------------------------------------------------------------------------
    for b in _KNOWN_BRANDS:
        if re.search(rf"\b(what about|how about|show me (?:only )?|only|prefer)\s+{re.escape(b)}\b", lowered, re.I):
            return FollowUpType.BRAND_FILTER
        if lowered in (b.lower(), f"what about {b.lower()}", f"how about {b.lower()}", f"show me {b.lower()}", f"only {b.lower()}"):
            return FollowUpType.BRAND_FILTER

    # -------------------------------------------------------------------------
    # 16. USE CASE UPDATE
    # -------------------------------------------------------------------------
    if re.search(r"\b(actually i need it for|only for college|only for coding|only for work)\b", lowered):
        return FollowUpType.USE_CASE_UPDATE

    # -------------------------------------------------------------------------
    # 17. CONVERSATIONAL FALLBACK WITHIN ACTIVE CONTEXT
    # -------------------------------------------------------------------------
    if len(lowered.split()) <= 10:
        if any(w in lowered for w in ("battery", "display", "screen", "camera", "storage", "ram", "warranty", "speed", "quality", "first", "second", "third", "one")):
            return FollowUpType.PRODUCT_QUESTION
        if any(w in lowered for w in ("cheaper", "lowest", "less")):
            return FollowUpType.CHEAPER_OPTION
        return FollowUpType.SPEC_UPDATE

    return FollowUpType.NEW_SEARCH


def update_requirements_from_follow_up(
    session: AskSession,
    follow_up_query: str,
    action: FollowUpType,
) -> Tuple[ShoppingRequirements, Dict[str, Any]]:
    """
    Applies the classified follow-up delta to existing session requirements.
    Preserves all unaffected constraints while updating only the modified dimensions.
    Returns: (updated_requirements, intent_update_dict)
    """
    reqs = copy.deepcopy(session.requirements)
    lowered = follow_up_query.lower()
    intent_update: Dict[str, Any] = {"action": action.value, "changes": {}}

    # 1. BRAND_FILTER or SAME_REQUIREMENTS
    if action in (FollowUpType.BRAND_FILTER, FollowUpType.SAME_REQUIREMENTS):
        matched_brands = []
        for b in _KNOWN_BRANDS:
            if re.search(rf"\b{re.escape(b)}\b", follow_up_query, re.I):
                matched_brands.append(b)
        if matched_brands:
            reqs.brand_preferences = matched_brands
            intent_update["changes"]["brand_preferences"] = matched_brands
            brand_token = matched_brands[0]
            cat_token = (reqs.product_type or reqs.sub_category or reqs.category or "laptop").replace("_", " ")
            reqs.clean_search_query = f"{brand_token} {cat_token}".strip()

    # 2. PRIORITY_CHANGE or BETTER_OPTION
    elif action in (FollowUpType.PRIORITY_CHANGE, FollowUpType.BETTER_OPTION):
        if "gaming" in lowered:
            reqs.priority_weights["gaming"] = "high"
            if "gaming" not in reqs.use_case:
                reqs.use_case.append("gaming")
            reqs.priority_order = ["gaming"]
            reqs.primary_requirement = "gaming"
            reqs.required_specs["gpu"] = "dedicated"
            intent_update["changes"]["priority_weights"] = {"gaming": "high"}
            intent_update["changes"]["priority_order"] = ["gaming"]
            intent_update["changes"]["primary_requirement"] = "gaming"
            cat_token = reqs.product_type or reqs.category or "laptop"
            if reqs.brand_preferences:
                reqs.clean_search_query = f"{reqs.brand_preferences[0]} gaming {cat_token}".strip()
            else:
                reqs.clean_search_query = f"gaming {cat_token}".strip()
        elif re.search(r"\b(ai|ml|machine\s*learning|deep\s*learning|data\s*science|llm|llms)\b", lowered):
            reqs.priority_weights["ai_ml"] = "high"
            if "ai_ml" not in reqs.use_case:
                reqs.use_case.append("ai_ml")
            reqs.priority_order = ["ai_ml"]
            reqs.primary_requirement = "ai_ml"
            reqs.required_specs["gpu"] = "dedicated"
            reqs.required_specs["ram"] = "16GB"
            reqs.ram_min_gb = 16
            intent_update["changes"]["priority_weights"] = {"ai_ml": "high"}
            intent_update["changes"]["priority_order"] = ["ai_ml"]
            intent_update["changes"]["primary_requirement"] = "ai_ml"
            cat_token = reqs.product_type or reqs.category or "laptop"
            b_str = f"under {int(reqs.budget_max)}" if reqs.budget_max else ""
            reqs.clean_search_query = f"{cat_token} RTX dedicated graphics 16GB {b_str}".strip()
        elif "coding" in lowered:
            reqs.priority_weights["coding"] = "high"
            if "coding" not in reqs.use_case:
                reqs.use_case.append("coding")
            reqs.priority_order = ["coding"]
            reqs.primary_requirement = "coding"
            intent_update["changes"]["priority_weights"] = {"coding": "high"}
            intent_update["changes"]["priority_order"] = ["coding"]
        elif "camera" in lowered:
            reqs.priority_weights["camera"] = "high"
            if "camera" not in reqs.use_case:
                reqs.use_case.append("camera")
            reqs.priority_order = ["camera"]
            reqs.primary_requirement = "camera"
            intent_update["changes"]["priority_weights"] = {"camera": "high"}
            intent_update["changes"]["priority_order"] = ["camera"]
        elif "college" in lowered or "student" in lowered or "engineering" in lowered:
            reqs.priority_weights["college"] = "high"
            if "college" not in reqs.use_case and "engineering" not in reqs.use_case:
                reqs.use_case.append("college")
            reqs.primary_requirement = "college"
            intent_update["changes"]["priority_weights"] = {"college": "high"}
        elif "video editing" in lowered or "video_editing" in lowered:
            reqs.priority_weights["video_editing"] = "high"
            if "video_editing" not in reqs.use_case:
                reqs.use_case.append("video_editing")
            reqs.priority_order = ["video_editing"]
            reqs.primary_requirement = "video_editing"
            intent_update["changes"]["priority_weights"] = {"video_editing": "high"}
            intent_update["changes"]["priority_order"] = ["video_editing"]

    # 3. CHEAPER_OPTION
    elif action == FollowUpType.CHEAPER_OPTION:
        curr_rec = session.current_recommendation or (session.products[0] if session.products else None)
        if curr_rec and curr_rec.price:
            new_target = round(curr_rec.price * 0.90, -2)
            reqs.budget_max = new_target
            intent_update["changes"]["budget_max"] = new_target
        elif reqs.budget_max:
            new_target = round(reqs.budget_max * 0.85, -2)
            reqs.budget_max = new_target
            intent_update["changes"]["budget_max"] = new_target

    # 4. SPEC_UPDATE
    elif action == FollowUpType.SPEC_UPDATE:
        # Check budget updates
        budget_match = re.search(r"(?:budget|under|make it|spend|can spend|upto|up to|increase (?:my )?budget to|increase to|to|is)\s*(?:₹|rs\.?|inr)?\s*([0-9]{1,2}(?:,[0-9]{2,3})*(?:,[0-9]{3})|[0-9]{4,7})", lowered)
        if budget_match:
            try:
                num_str = budget_match.group(1).replace(",", "")
                new_budget = float(num_str)
                reqs.budget_max = new_budget
                intent_update["changes"]["budget_max"] = new_budget
            except ValueError:
                pass

        # Check RAM update (e.g. "What about 32GB RAM?")
        ram_match = re.search(r"\b(\d+)\s*gb\s*ram\b", lowered)
        if ram_match:
            new_ram = int(ram_match.group(1))
            reqs.ram_min_gb = new_ram
            reqs.required_specs["ram_min_gb"] = new_ram
            reqs.required_specs["ram"] = f"{new_ram}GB"
            intent_update["changes"]["ram_min_gb"] = new_ram

        # Check storage update
        storage_match = re.search(r"\b(\d+)\s*(gb|tb)\s*(ssd|hdd|storage)\b", lowered)
        if storage_match:
            amt = int(storage_match.group(1))
            unit = storage_match.group(2).lower()
            stype = storage_match.group(3).upper()
            storage_gb = amt * 1024 if unit == "tb" else amt
            reqs.storage_min_gb = storage_gb
            reqs.storage_type = stype
            reqs.required_specs["storage_min_gb"] = storage_gb
            reqs.required_specs["storage_type"] = stype
            intent_update["changes"]["storage_min_gb"] = storage_gb

        # Check color update (e.g. "What about black?")
        for col in ("black", "blue", "white", "grey", "silver", "red", "green"):
            if re.search(rf"\b{col}\b", lowered):
                reqs.color = col
                intent_update["changes"]["color"] = col
                if reqs.clean_search_query and col not in reqs.clean_search_query:
                    reqs.clean_search_query = f"{col} {reqs.clean_search_query}"

    # 5. REMOVE_CONSTRAINT
    elif action == FollowUpType.REMOVE_CONSTRAINT:
        if "budget" in lowered or "limit" in lowered:
            reqs.budget_max = None
            reqs.removed_constraints.append("budget_max")
            intent_update["changes"]["removed_constraints"] = ["budget_max"]
        for uc in ("gaming", "coding", "video_editing", "college", "camera"):
            if f"don't care about {uc}" in lowered or f"no {uc}" in lowered or f"remove {uc}" in lowered or f"not for {uc}" in lowered:
                if uc in reqs.use_case:
                    reqs.use_case.remove(uc)
                if uc in reqs.priority_order:
                    reqs.priority_order.remove(uc)
                reqs.priority_weights.pop(uc, None)
                reqs.removed_constraints.append(uc)
                intent_update["changes"]["removed_constraints"] = [uc]

    # 6. ALTERNATIVE_REQUEST
    elif action == FollowUpType.ALTERNATIVE_REQUEST:
        intent_update["changes"]["objective"] = "alternative"

    # 7. USE_CASE_UPDATE
    elif action == FollowUpType.USE_CASE_UPDATE:
        if "college" in lowered:
            reqs.use_case = ["college"]
            reqs.primary_requirement = "college"
            intent_update["changes"]["use_case"] = ["college"]
        elif "coding" in lowered:
            reqs.use_case = ["coding"]
            reqs.primary_requirement = "coding"
            intent_update["changes"]["use_case"] = ["coding"]

    # 8. NEW_SEARCH
    elif action == FollowUpType.NEW_SEARCH:
        return ShoppingRequirements(), {"action": action.value, "reset": True}

    return reqs, intent_update
