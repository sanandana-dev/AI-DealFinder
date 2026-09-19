from app.normalize import normalize_color, normalize_gpu, normalize_ram, normalize_storage


def test_storage_variants_normalize_the_same():
    for text in ["128 gb", "128GB", "128-gb", "128 gigabytes", "iPhone 16 (128 GB) - Black"]:
        assert normalize_storage(text) == "128GB"


def test_storage_distinguishes_different_capacities():
    assert normalize_storage("128GB") != normalize_storage("256GB")
    assert normalize_storage("1TB") == "1TB"


def test_ram_variants_normalize_the_same():
    for text in ["16 gb ram", "16GB DDR5", "ram 16 gb", "Laptop with 16 GB RAM"]:
        assert normalize_ram(text) == "16GB"


def test_gpu_aliases_normalize_to_canonical_form():
    assert normalize_gpu("RTX4050") == "RTX 4050"
    assert normalize_gpu("NVIDIA GeForce RTX 4050") == "RTX 4050"
    assert normalize_gpu("RTX 4050 6GB") == "RTX 4050"
    assert normalize_gpu("RTX4060") == "RTX 4060"
    assert normalize_gpu("RTX4050") != normalize_gpu("RTX4060")


def test_color_groups_marketing_names():
    group, raw = normalize_color("iPhone 16 Midnight")
    assert group == "black"
    assert raw and "midnight" in raw.lower()


def test_ram_and_storage_never_swap_when_both_labeled():
    """Regression test: a listing with raw_specs={'ram': '16GB', 'storage':
    '512GB'} must not let the storage field pick up the RAM value (or vice
    versa) just because both happen to look like '<number>GB'."""
    from app.models import ExtractionMethod, RawOffer
    from app.normalize import normalize_offer_specs

    offer = RawOffer(
        store_id="s", store_name="S", source_title="Gaming Laptop RTX 4050 16GB RAM 512GB SSD",
        url="https://x", raw_price=1000,
        raw_specs={"gpu": "RTX 4050", "ram": "16GB", "storage": "512GB", "screen_size": '15.6"'},
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
    )
    specs = normalize_offer_specs(offer)
    assert specs.ram == "16GB"
    assert specs.storage == "512GB"
