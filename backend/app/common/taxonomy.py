"""
DealFinder Category Taxonomy & Hierarchical Mappings.

Defines the 8 primary shopping verticals, subcategories, filter dimensions,
and allowed store mappings for targeted scraper routing.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

TAXONOMY: Dict[str, Dict[str, Any]] = {
    "electronics": {
        "name": "Electronics",
        "slug": "electronics",
        "tagline": "Find better tech without overpaying.",
        "icon": "📱",
        "subcategories": [
            {"name": "Mobiles", "slug": "mobiles", "keywords": ["mobile", "phone", "smartphone", "iphone", "galaxy", "android"]},
            {"name": "Laptops & PCs", "slug": "laptops-pc", "keywords": ["laptop", "pc", "desktop", "macbook", "computer", "ultrabook"]},
            {"name": "Audio", "slug": "audio", "keywords": ["audio", "headphone", "earphone", "earbuds", "speaker", "soundbar", "anc"]},
            {"name": "TVs & Displays", "slug": "tvs-displays", "keywords": ["tv", "television", "monitor", "display", "oled", "qled"]},
            {"name": "Cameras", "slug": "cameras", "keywords": ["camera", "dslr", "mirrorless", "action cam", "lens"]},
            {"name": "Tablets", "slug": "tablets", "keywords": ["tablet", "ipad", "tab"]},
            {"name": "Smartwatches", "slug": "smartwatches", "keywords": ["smartwatch", "watch", "fitness tracker", "band"]},
            {"name": "Accessories", "slug": "accessories", "keywords": ["charger", "cable", "case", "power bank", "adapter"]},
            {"name": "Components", "slug": "components", "keywords": ["cpu", "processor", "motherboard", "ssd", "ram", "storage"]},
        ],
        "stores": ["amazon", "flipkart", "croma", "reliancedigital", "tatacliq"],
        "attributes": ["brand", "ram", "storage", "processor", "screen_size", "model"],
    },
    "fashion": {
        "name": "Fashion",
        "slug": "fashion",
        "tagline": "Curated styles, authentic discounts.",
        "icon": "👕",
        "subcategories": [
            {"name": "Men", "slug": "men", "keywords": ["men", "mens", "shirt", "tshirt", "t-shirt", "jeans", "trousers", "pants", "hoodie"]},
            {"name": "Women", "slug": "women", "keywords": ["women", "womens", "dress", "kurta", "kurti", "top", "saree", "skirt"]},
            {"name": "Kids", "slug": "kids", "keywords": ["kids", "children", "boys", "girls", "baby"]},
            {"name": "Shoes", "slug": "shoes", "keywords": ["shoes", "sneakers", "boots", "sandals", "footwear", "loafers"]},
            {"name": "Bags", "slug": "bags", "keywords": ["bag", "backpack", "handbag", "wallet", "luggage", "suitcase"]},
            {"name": "Accessories", "slug": "accessories", "keywords": ["belt", "sunglasses", "scarf", "jewelry", "cap", "hat"]},
            {"name": "Sportswear", "slug": "sportswear", "keywords": ["sportswear", "tracksuit", "activewear", "gym wear"]},
        ],
        "stores": ["myntra", "ajio", "amazon", "flipkart", "meesho", "tatacliq", "snapdeal"],
        "attributes": ["brand", "gender", "size", "color", "material", "fit", "style"],
    },
    "home-living": {
        "name": "Home & Living",
        "slug": "home-living",
        "tagline": "Upgrade your living space for less.",
        "icon": "🛋️",
        "subcategories": [
            {"name": "Furniture", "slug": "furniture", "keywords": ["sofa", "chair", "table", "desk", "bed", "wardrobe", "furniture"]},
            {"name": "Kitchen", "slug": "kitchen", "keywords": ["kitchen", "cookware", "pan", "pot", "blender", "mixer", "cutlery"]},
            {"name": "Appliances", "slug": "appliances", "keywords": ["refrigerator", "fridge", "washing machine", "microwave", "air conditioner", "ac", "vacuum"]},
            {"name": "Home Decor", "slug": "home-decor", "keywords": ["decor", "vase", "painting", "wall art", "clock", "curtain", "rug"]},
            {"name": "Lighting", "slug": "lighting", "keywords": ["light", "lamp", "led", "ceiling light", "bulb", "chandelier"]},
            {"name": "Bedroom", "slug": "bedroom", "keywords": ["mattress", "pillow", "bedsheet", "blanket", "comforter"]},
            {"name": "Bathroom", "slug": "bathroom", "keywords": ["towel", "shower", "bath mat", "faucet", "mirror"]},
            {"name": "Storage", "slug": "storage", "keywords": ["storage", "organizer", "box", "rack", "shelf"]},
        ],
        "stores": ["amazon", "flipkart", "snapdeal"],
        "attributes": ["room", "material", "dimensions", "type"],
    },
    "gaming": {
        "name": "Gaming",
        "slug": "gaming",
        "tagline": "Gear up with verified hardware deals.",
        "icon": "🎮",
        "subcategories": [
            {"name": "Gaming Laptops", "slug": "gaming-laptops", "keywords": ["gaming laptop", "rog", "tuf", "predator", "legion", "alienware"]},
            {"name": "Gaming PCs", "slug": "gaming-pcs", "keywords": ["gaming pc", "gaming desktop", "rig"]},
            {"name": "GPUs", "slug": "gpus", "keywords": ["gpu", "graphics card", "rtx", "gtx", "radeon", "geforce"]},
            {"name": "Consoles", "slug": "consoles", "keywords": ["ps5", "playstation", "xbox", "nintendo switch", "console"]},
            {"name": "Games", "slug": "games", "keywords": ["video game", "game cd", "ps5 game", "xbox game"]},
            {"name": "Controllers", "slug": "controllers", "keywords": ["controller", "gamepad", "joystick", "dualshock", "dualsense"]},
            {"name": "Peripherals", "slug": "peripherals", "keywords": ["gaming mouse", "gaming keyboard", "mechanical keyboard", "gaming headset"]},
        ],
        "stores": ["amazon", "flipkart", "croma", "reliancedigital"],
        "attributes": ["gpu", "cpu", "ram", "refresh_rate", "platform"],
    },
    "beauty": {
        "name": "Beauty",
        "slug": "beauty",
        "tagline": "Real discounts on skincare, cosmetics, and wellness.",
        "icon": "🧴",
        "subcategories": [
            {"name": "Skincare", "slug": "skincare", "keywords": ["skincare", "serum", "moisturizer", "sunscreen", "cleanser", "face wash"]},
            {"name": "Makeup", "slug": "makeup", "keywords": ["makeup", "lipstick", "foundation", "eyeliner", "mascara", "palette"]},
            {"name": "Haircare", "slug": "haircare", "keywords": ["shampoo", "conditioner", "hair oil", "hair mask", "hair dryer"]},
            {"name": "Fragrance", "slug": "fragrance", "keywords": ["perfume", "fragrance", "cologne", "body mist", "deodorant"]},
            {"name": "Personal Care", "slug": "personal-care", "keywords": ["body wash", "lotion", "soap", "oral care", "shaving"]},
        ],
        "stores": ["amazon", "flipkart", "tatacliq"],
        "attributes": ["brand", "skin_type", "volume", "formulation"],
    },
    "automotive": {
        "name": "Automotive",
        "slug": "automotive",
        "tagline": "Certified parts, tools, and auto accessories.",
        "icon": "🚗",
        "subcategories": [
            {"name": "Car Accessories", "slug": "car-accessories", "keywords": ["car accessory", "dash cam", "car charger", "seat cover", "car perfume"]},
            {"name": "Bike Accessories", "slug": "bike-accessories", "keywords": ["helmet", "riding jacket", "bike cover", "riding gloves"]},
            {"name": "Parts", "slug": "parts", "keywords": ["spark plug", "brake pad", "wiper", "headlight", "filter", "battery"]},
            {"name": "Tools", "slug": "tools", "keywords": ["jack", "tire inflator", "wrench", "tool kit", "pressure gauge"]},
            {"name": "Car Care", "slug": "car-care", "keywords": ["car polish", "car shampoo", "microfiber", "wax", "ceramic coating"]},
        ],
        "stores": ["amazon", "flipkart", "snapdeal"],
        "attributes": ["vehicle_type", "compatibility", "brand"],
    },
    "sports-fitness": {
        "name": "Sports & Fitness",
        "slug": "sports-fitness",
        "tagline": "Performance gear at honest prices.",
        "icon": "🏋️",
        "subcategories": [
            {"name": "Gym Equipment", "slug": "gym-equipment", "keywords": ["dumbbell", "treadmill", "barbell", "resistance band", "bench", "kettlebell"]},
            {"name": "Running", "slug": "running", "keywords": ["running shoes", "hydration pack", "running shorts", "marathon"]},
            {"name": "Cycling", "slug": "cycling", "keywords": ["cycle", "bicycle", "helmet", "bike lock", "cycling jersey"]},
            {"name": "Outdoor", "slug": "outdoor", "keywords": ["tent", "sleeping bag", "camping", "hiking", "trekking poles"]},
            {"name": "Sportswear", "slug": "sportswear", "keywords": ["gym wear", "compression", "sports bra", "sweatpants"]},
        ],
        "stores": ["amazon", "flipkart"],
        "attributes": ["sport", "equipment_type", "size", "weight"],
    },
    "books-stationery": {
        "name": "Books & Stationery",
        "slug": "books-stationery",
        "tagline": "Read and create without overpaying.",
        "icon": "📚",
        "subcategories": [
            {"name": "Books", "slug": "books", "keywords": ["book", "novel", "paperback", "hardcover", "bestseller", "fiction", "non-fiction"]},
            {"name": "School", "slug": "school", "keywords": ["school books", "textbook", "notebook", "pencil box", "geometry box"]},
            {"name": "College", "slug": "college", "keywords": ["college books", "engineering books", "medical books", "reference"]},
            {"name": "Office", "slug": "office", "keywords": ["pen", "diary", "planner", "stapler", "desk organizer", "printer paper"]},
            {"name": "Art Supplies", "slug": "art-supplies", "keywords": ["paint", "canvas", "sketchbook", "markers", "drawing pencils", "brush"]},
        ],
        "stores": ["amazon", "flipkart", "snapdeal"],
        "attributes": ["author", "format", "edition", "language", "isbn"],
    },
}


def get_taxonomy() -> Dict[str, Dict[str, Any]]:
    """Return the entire 8-category taxonomy hierarchy."""
    return TAXONOMY


def get_category(slug: str) -> Optional[Dict[str, Any]]:
    """Look up a primary category by its slug."""
    return TAXONOMY.get(slug.lower().strip())


def get_subcategory(cat_slug: str, subcat_slug: str) -> Optional[Dict[str, Any]]:
    """Look up a subcategory under a primary category."""
    cat = get_category(cat_slug)
    if not cat:
        return None
    for sub in cat.get("subcategories", []):
        if sub["slug"] == subcat_slug.lower().strip():
            return sub
    return None


def detect_category_from_text(text: str) -> Optional[str]:
    """
    Deterministic rule-based category classifier based on keyword matches.
    Returns primary category slug if a vertical is strongly indicated.
    """
    lowered = text.lower()
    scores: Dict[str, int] = {}

    for cat_slug, cat_data in TAXONOMY.items():
        score = 0
        # Check category name and slug
        if cat_slug in lowered or cat_data["name"].lower() in lowered:
            score += 5

        # Check subcategories and keywords
        for sub in cat_data.get("subcategories", []):
            if sub["slug"] in lowered or sub["name"].lower() in lowered:
                score += 4
            for kw in sub.get("keywords", []):
                pattern = rf"\b{re.escape(kw)}s?\b"
                if re.search(pattern, lowered):
                    score += 2

        if score > 0:
            scores[cat_slug] = score

    if scores:
        # Return category with highest match score
        best_cat = max(scores.items(), key=lambda x: x[1])
        if best_cat[1] >= 2:
            return best_cat[0]

    return None
