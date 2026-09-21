from datetime import datetime, timezone
from app.models import NormalizedOffer, NormalizedSpecs, Availability, ExtractionMethod
from app.matching import specs_conflict, group_offers_into_variants


def make_offer(
    offer_id: str,
    title: str,
    brand: str,
    model: str,
    storage: str = None,
    ram: str = None,
    gpu: str = None,
    color: str = None,
    generation: str = None,
    bundle: str = None,
    price: float = 50000.0,
) -> NormalizedOffer:
    return NormalizedOffer(
        offer_id=offer_id,
        store_id="store_test",
        store_name="Test Store",
        url=f"https://example.com/p/{offer_id}",
        source_title=title,
        price=price,
        final_price=price,
        availability=Availability.IN_STOCK,
        specs=NormalizedSpecs(
            brand=brand,
            model=model,
            storage=storage,
            ram=ram,
            gpu=gpu,
            color=color,
            generation=generation,
            bundle=bundle,
        ),
        extraction_method=ExtractionMethod.CSS_SELECTOR,
        checked_at=datetime.now(timezone.utc),
    )


def test_reject_storage_mismatch_128gb_vs_256gb():
    """Never merge 128GB and 256GB variants."""
    a = make_offer("1", "Apple iPhone 15 128GB Black", "Apple", "iphone-15", storage="128GB")
    b = make_offer("2", "Apple iPhone 15 256GB Black", "Apple", "iphone-15", storage="256GB")

    conflict = specs_conflict(a.specs, b.specs)
    assert conflict is not None
    assert "storage" in conflict

    groups = group_offers_into_variants([a, b])
    assert len(groups) == 2


def test_reject_ram_mismatch_8gb_vs_16gb():
    """Never merge 8GB and 16GB RAM laptop models."""
    a = make_offer("1", "Dell XPS 13 8GB RAM 512GB", "Dell", "xps-13", ram="8GB", storage="512GB")
    b = make_offer("2", "Dell XPS 13 16GB RAM 512GB", "Dell", "xps-13", ram="16GB", storage="512GB")

    conflict = specs_conflict(a.specs, b.specs)
    assert conflict is not None
    assert "ram" in conflict

    groups = group_offers_into_variants([a, b])
    assert len(groups) == 2


def test_reject_gpu_mismatch_rtx4050_vs_rtx4060():
    """Never merge RTX 4050 and RTX 4060 gaming laptops."""
    a = make_offer("1", "Acer Nitro 5 RTX 4050 16GB", "Acer", "nitro-5", gpu="RTX 4050", ram="16GB")
    b = make_offer("2", "Acer Nitro 5 RTX 4060 16GB", "Acer", "nitro-5", gpu="RTX 4060", ram="16GB")

    conflict = specs_conflict(a.specs, b.specs)
    assert conflict is not None
    assert "gpu" in conflict

    groups = group_offers_into_variants([a, b])
    assert len(groups) == 2


def test_reject_color_mismatch():
    """Different color variants should not be merged when color is known."""
    a = make_offer("1", "Apple iPhone 16 128GB Black", "Apple", "iphone-16", storage="128GB", color="black")
    b = make_offer("2", "Apple iPhone 16 128GB White", "Apple", "iphone-16", storage="128GB", color="white")

    conflict = specs_conflict(a.specs, b.specs)
    assert conflict is not None
    assert "color" in conflict


def test_reject_generation_mismatch():
    """Different generations (9th Gen vs 10th Gen) must be separate variants."""
    a = make_offer("1", "Apple iPad 9th Gen 64GB", "Apple", "ipad", storage="64GB", generation="9th Gen")
    b = make_offer("2", "Apple iPad 10th Gen 64GB", "Apple", "ipad", storage="64GB", generation="10th Gen")

    conflict = specs_conflict(a.specs, b.specs)
    assert conflict is not None
    assert "generation" in conflict


def test_reject_bundle_mismatch():
    """Standalone product vs Bundle package must remain distinct."""
    a = make_offer("1", "Sony PS5 Console", "Sony", "playstation-5", bundle=None)
    b = make_offer("2", "Sony PS5 Console Combo with Extra Controller", "Sony", "playstation-5", bundle="combo")

    conflict = specs_conflict(a.specs, b.specs)
    assert conflict is not None
    assert "bundle" in conflict
