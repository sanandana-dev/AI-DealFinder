from datetime import datetime, timezone

from app.matching import group_offers_into_variants, specs_conflict
from app.models import Availability, ExtractionMethod, NormalizedOffer, NormalizedSpecs


def make_offer(store_id, title, **spec_kwargs) -> NormalizedOffer:
    specs = NormalizedSpecs(**spec_kwargs)
    return NormalizedOffer(
        offer_id=f"{store_id}:{title}",
        store_id=store_id,
        store_name=store_id.title(),
        url=f"https://{store_id}.teststore.in/p",
        source_title=title,
        price=1000.0,
        final_price=1000.0,
        availability=Availability.IN_STOCK,
        specs=specs,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=datetime.now(timezone.utc),
    )


def test_128gb_and_256gb_never_merge():
    a = make_offer("techbazaar", "Apple iPhone 16 128GB Black", brand="Apple", model="iphone-16", storage="128GB", color="black")
    b = make_offer("clickmart", "Apple iPhone 16 256GB Black", brand="Apple", model="iphone-16", storage="256GB", color="black")
    assert specs_conflict(a.specs, b.specs) is not None

    groups = group_offers_into_variants([a, b])
    assert len(groups) == 2, "128GB and 256GB must never be grouped as the same variant"


def test_rtx4050_and_rtx4060_never_merge():
    a = make_offer("techbazaar", "XYZ Gaming Laptop RTX 4050 16GB 512GB", brand="Acer", model="xyz", gpu="RTX 4050", ram="16GB")
    b = make_offer("clickmart", "XYZ Gaming Laptop RTX 4060 16GB 512GB", brand="Acer", model="xyz", gpu="RTX 4060", ram="16GB")
    groups = group_offers_into_variants([a, b])
    assert len(groups) == 2, "RTX 4050 and RTX 4060 must never be grouped as the same variant"


def test_same_variant_different_stores_merges():
    a = make_offer("techbazaar", "Apple iPhone 16 (128 GB) - Black", brand="Apple", model="iphone-16", storage="128GB", color="black")
    b = make_offer("clickmart", "Apple iPhone 16 128GB Black", brand="Apple", model="iphone-16", storage="128GB", color="black")
    groups = group_offers_into_variants([a, b])
    assert len(groups) == 1, "Same product from two stores should merge into one variant"
    assert len(groups[0]) == 2


def test_different_brand_never_merges_even_with_similar_title():
    a = make_offer("techbazaar", "Gaming Laptop RTX 4050", brand="Acer", gpu="RTX 4050")
    b = make_offer("clickmart", "Gaming Laptop RTX 4050", brand="Dell", gpu="RTX 4050")
    groups = group_offers_into_variants([a, b])
    assert len(groups) == 2
