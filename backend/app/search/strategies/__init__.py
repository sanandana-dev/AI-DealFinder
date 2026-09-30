"""
Category Strategies for targeted retailer scraping and ranking.
"""
from .base import BaseCategoryStrategy
from .electronics import ElectronicsStrategy
from .fashion import FashionStrategy
from .home import HomeLivingStrategy
from .gaming import GamingStrategy
from .beauty import BeautyStrategy
from .automotive import AutomotiveStrategy
from .sports import SportsFitnessStrategy
from .books import BooksStationeryStrategy

_electronics = ElectronicsStrategy()
_fashion = FashionStrategy()

STRATEGY_REGISTRY = {
    "electronics": _electronics,
    "mobiles": _electronics,
    "smartphones": _electronics,
    "laptops": _electronics,
    "audio": _electronics,
    "smartwatches": _electronics,
    "tablets": _electronics,
    "television": _electronics,
    "fashion": _fashion,
    "clothing": _fashion,
    "apparel": _fashion,
    "home-living": HomeLivingStrategy(),
    "gaming": GamingStrategy(),
    "beauty": BeautyStrategy(),
    "automotive": AutomotiveStrategy(),
    "sports-fitness": SportsFitnessStrategy(),
    "books-stationery": BooksStationeryStrategy(),
}


def get_strategy_for_category(category_slug: str | None) -> BaseCategoryStrategy:
    """Return category-specific strategy or default ElectronicsStrategy."""
    if category_slug and category_slug in STRATEGY_REGISTRY:
        return STRATEGY_REGISTRY[category_slug]
    return STRATEGY_REGISTRY["electronics"]
