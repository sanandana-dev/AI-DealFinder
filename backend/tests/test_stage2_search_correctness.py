"""
Stage 2: Search Correctness, Label Extraction, Tri-State Requirements, and Matching Integrity.

Comprehensive verification of:
- S2.1 Query Parser requirements & exclusion parsing across test matrix
- S2.2 Label-aware spec extraction & provenance
- S2.3 Tri-state requirements verification and accessory filtering
- S2.4 Deterministic variant grouping and anti-merging rules
- S2.6 Deterministic brand extraction across PYTHONHASHSEED values
"""
import os
import subprocess
import sys
import pytest

from app.models import (
    Availability,
    ExtractionMethod,
    NormalizedOffer,
    NormalizedSpecs,
    ParsedIntent,
    RawOffer,
    SpecRequirement,
    utcnow,
)
from app.normalize import (
    extract_cpu,
    extract_specs_with_provenance,
    normalize_brand,
    normalize_offer_specs,
    normalize_ram,
    normalize_storage,
)
from app.query_parser import parse_query
from app.requirements import (
    OfferEligibility,
    RequirementVerdict,
    check_offer_relevance,
    check_offer_requirements,
)
from app.matching import group_offers_into_variants


# ---------------------------------------------------------------------------
# S2.1 Query Parser: Spec Matrix & Category Matrix
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "query, expected_max_price, expected_req_fields, expected_excluded",
    [
        ("gaming laptop RTX 4050 16GB RAM under 70000", 70000.0, {"gpu", "ram"}, set()),
        ("laptop with 16GB RAM and 512GB SSD under 60000", 60000.0, {"ram", "storage"}, set()),
        ("smartphone 8GB RAM 128GB storage under 20000", 20000.0, {"ram", "storage"}, set()),
        ("monitor 27 inch 4K under 30000", 30000.0, {"screen_size"}, set()),
        ("laptop i7 16GB RAM under 80000", 80000.0, {"cpu", "ram"}, set()),
        ("tablet 10 inch under 15000", 15000.0, {"screen_size"}, set()),
        ("laptop Ryzen 5 16GB RAM under 55000", 55000.0, {"cpu", "ram"}, set()),
        ("smartphone not samsung under 25000", 25000.0, set(), {"Samsung"}),
        ("laptop under 50000 8GB RAM", 50000.0, {"ram"}, set()),
        ("laptop exactly 16GB RAM 512GB SSD", None, {"ram", "storage"}, set()),
    ],
)
def test_stage2_spec_query_matrix(query, expected_max_price, expected_req_fields, expected_excluded):
    intent = parse_query(query)
    if expected_max_price is not None:
        assert intent.max_price == expected_max_price
    
    req_fields = {r.field for r in intent.requirements}
    for f in expected_req_fields:
        assert f in req_fields, f"Expected {f} in parsed requirements for '{query}', got {req_fields}"
    
    if expected_excluded:
        for ex in expected_excluded:
            assert ex in intent.excluded_brands, f"Expected {ex} in excluded brands for '{query}'"


@pytest.mark.parametrize(
    "query, expected_category",
    [
        ("gaming laptop under 60000", "laptops"),
        ("laptop under 50000", "laptops"),
        ("laptop bag under 2000", "laptop bags"),
        ("mobile phone under 20000", "smartphones/mobile phones"),
        ("shirt for boys under 500", "boys shirts"),
        ("wireless earbuds with good battery", "earbuds"),
        ("sony wireless headphones", "audio"),
        ("oversized t-shirt for men", "fashion"),
        ("running shoes size 10", "fashion"),
        ("jeans under 1500", "fashion"),
        ("apple ipad tablet", "tablets"),
        ("smartwatch with heart rate monitor", "smartwatches"),
        ("27 inch 4k monitor", "television"),
        ("55 inch 4k smart tv", "television"),
        ("laptop stand under 1000", "laptop accessories"),
    ],
)
def test_stage2_category_matrix(query, expected_category):
    intent = parse_query(query)
    assert intent.category == expected_category, f"Expected category '{expected_category}' for '{query}', got '{intent.category}'"


def test_stage2_query_exact_ram_operator():
    intent = parse_query("laptop exactly 16GB RAM")
    ram_reqs = [r for r in intent.requirements if r.field == "ram"]
    assert len(ram_reqs) == 1
    assert ram_reqs[0].op == "eq"
    assert ram_reqs[0].value_canonical == 16


# ---------------------------------------------------------------------------
# S2.2 Spec Extraction with Provenance
# ---------------------------------------------------------------------------

def test_stage2_spec_extraction_provenance():
    # 1. 16GB RAM 512GB SSD
    r1, s1, prov1 = extract_specs_with_provenance("HP Pavilion 16GB RAM 512GB SSD Laptop")
    assert r1 == "16GB"
    assert s1 == "512GB"
    assert prov1.get("ram") == "title_labeled"
    assert prov1.get("storage") == "title_labeled"

    # 2. 512GB SSD 16GB RAM (reversed order)
    r2, s2, prov2 = extract_specs_with_provenance("Dell Inspiron 512GB SSD 16GB RAM Core i5")
    assert r2 == "16GB"
    assert s2 == "512GB"
    assert prov2.get("ram") == "title_labeled"
    assert prov2.get("storage") == "title_labeled"

    # 3. 8GB+128GB phone format
    r3, s3, prov3 = extract_specs_with_provenance("Redmi Note 13 (8GB+128GB)")
    assert r3 == "8GB"
    assert s3 == "128GB"
    assert prov3.get("ram") == "title_labeled"
    assert prov3.get("storage") == "title_labeled"

    # 4. (6GB RAM, 128GB)
    r4, s4, prov4 = extract_specs_with_provenance("Samsung Galaxy M14 (6GB RAM, 128GB)")
    assert r4 == "6GB"
    assert s4 == "128GB"
    assert prov4.get("ram") == "title_labeled"
    assert prov4.get("storage") == "title_labeled"

    # 5. 1TB SSD 16GB DDR5
    r5, s5, prov5 = extract_specs_with_provenance("Acer Predator 1TB SSD 16GB DDR5 RTX 4060")
    assert r5 == "16GB"
    assert s5 == "1TB"
    assert prov5.get("ram") == "title_labeled"
    assert prov5.get("storage") == "title_labeled"

    # 6. RAM 8 GB / 256 GB SSD
    r6, s6, prov6 = extract_specs_with_provenance("Lenovo IdeaPad RAM 8 GB / 256 GB SSD")
    assert r6 == "8GB"
    assert s6 == "256GB"
    assert prov6.get("ram") == "title_labeled"
    assert prov6.get("storage") == "title_labeled"

    # 7. CPU extraction
    assert extract_cpu("MSI Thin Core i7-13620H 16GB RAM") == "Core i7-13620H"
    assert extract_cpu("ASUS TUF Ryzen 5 7535HS Gaming Laptop") == "Ryzen 5 7535HS"
    assert extract_cpu("Apple MacBook Air M3 8GB 256GB") == "M3"

    # 8. Ambiguous 8GB 128GB -> title_inferred
    r8, s8, prov8 = extract_specs_with_provenance("Budget Smartphone 8GB 128GB Blue")
    assert r8 == "8GB"
    assert s8 == "128GB"
    assert prov8.get("ram") == "title_inferred"
    assert prov8.get("storage") == "title_inferred"

    # 9. 16GB alone -> ram=16GB (inferred), storage=None
    r9, s9, prov9 = extract_specs_with_provenance("Asus Laptop 16GB Silver")
    assert r9 == "16GB"
    assert s9 is None
    assert prov9.get("ram") == "title_inferred"


# ---------------------------------------------------------------------------
# S2.3 Tri-State Requirements Verification & Hard Filtering
# ---------------------------------------------------------------------------

def _make_dummy_offer(title: str, price: float, brand: str = "Dell", ram: str = "16GB", storage: str = "512GB", gpu: str = None) -> NormalizedOffer:
    return NormalizedOffer(
        offer_id="off1",
        store_id="techbazaar",
        store_name="TechBazaar",
        url="https://example.com/p1",
        source_title=title,
        price=price,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=utcnow(),
        specs=NormalizedSpecs(
            brand=brand,
            model="Inspiron",
            ram=ram,
            storage=storage,
            gpu=gpu,
            product_type="laptop",
        ),
    )


def test_stage2_requirements_verdict_and_filtering():
    # Query: laptop 16GB RAM 512GB SSD under 60000
    intent = parse_query("laptop 16GB RAM 512GB SSD under 60000")

    # 1. 8GB RAM offer is VERIFIED_MISMATCH -> EXCLUDED
    offer_8gb = _make_dummy_offer("Dell Laptop 8GB RAM 512GB SSD", 55000, ram="8GB")
    elig, checks, _ = check_offer_requirements(offer_8gb, intent)
    assert elig == OfferEligibility.EXCLUDED
    assert any(c.verdict == "VERIFIED_MISMATCH" and c.field == "ram" for c in checks)

    # 2. 256GB storage offer is VERIFIED_MISMATCH -> EXCLUDED
    offer_256gb = _make_dummy_offer("Dell Laptop 16GB RAM 256GB SSD", 55000, storage="256GB")
    elig, checks, _ = check_offer_requirements(offer_256gb, intent)
    assert elig == OfferEligibility.EXCLUDED
    assert any(c.verdict == "VERIFIED_MISMATCH" and c.field == "storage" for c in checks)

    # 3. 32GB RAM offer is accepted under default gte operator -> QUALIFIED
    offer_32gb = _make_dummy_offer("Dell Laptop 32GB RAM 1TB SSD", 58000, ram="32GB", storage="1TB")
    elig, checks, _ = check_offer_requirements(offer_32gb, intent)
    assert elig == OfferEligibility.QUALIFIED

    # 4. Unknown RAM (None) -> UNVERIFIED
    offer_unknown = _make_dummy_offer("Dell Laptop 512GB SSD", 55000, ram=None)
    elig, checks, unv_fields = check_offer_requirements(offer_unknown, intent)
    assert elig == OfferEligibility.UNVERIFIED
    assert "ram" in unv_fields

    # 5. Over budget offer (> 60000 * 1.02) -> EXCLUDED
    offer_expensive = _make_dummy_offer("Dell Laptop 16GB RAM 512GB SSD", 65000)
    elig, checks, _ = check_offer_requirements(offer_expensive, intent)
    assert elig == OfferEligibility.EXCLUDED
    assert any(c.field in ("budget", "price_cap") and c.verdict == "VERIFIED_MISMATCH" for c in checks)


def test_stage2_exact_operator_rejection():
    # Query with exactly 16GB RAM
    intent = parse_query("laptop exactly 16GB RAM under 60000")
    offer_32gb = _make_dummy_offer("Dell Laptop 32GB RAM", 55000, ram="32GB")
    elig, checks, _ = check_offer_requirements(offer_32gb, intent)
    assert elig == OfferEligibility.EXCLUDED
    assert any(c.field == "ram" and c.verdict == "VERIFIED_MISMATCH" for c in checks)


def test_stage2_accessory_gate():
    # Searching for laptop must reject sleeve / bag / adapter
    intent = parse_query("Dell Inspiron laptop")
    acc1 = _make_dummy_offer("Dell Inspiron Laptop Sleeve Case Bag", 1200)
    rel1, reason1 = check_offer_relevance(acc1, intent)
    assert not rel1
    assert "accessory" in reason1

    acc2 = _make_dummy_offer("Tempered Glass Screen Protector for iPhone 16", 299)
    intent_phone = parse_query("iPhone 16")
    rel2, reason2 = check_offer_relevance(acc2, intent_phone)
    assert not rel2
    assert "accessory" in reason2


# ---------------------------------------------------------------------------
# S2.4 Deterministic Variant Matching & Conflict Guards
# ---------------------------------------------------------------------------

def test_stage2_variant_matching_anti_merge():
    # 1. iPhone 16 vs iPhone 16 Pro must NEVER merge
    off_16 = NormalizedOffer(
        offer_id="o1", store_id="s1", store_name="Store1", url="http://s1/1",
        source_title="Apple iPhone 16 128GB Black", price=79900,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=utcnow(),
        specs=NormalizedSpecs(brand="Apple", model="16", storage="128GB", color="black", product_type="smartphone"),
    )
    off_16_pro = NormalizedOffer(
        offer_id="o2", store_id="s2", store_name="Store2", url="http://s2/2",
        source_title="Apple iPhone 16 Pro 128GB Black", price=119900,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=utcnow(),
        specs=NormalizedSpecs(brand="Apple", model="16-pro", storage="128GB", color="black", product_type="smartphone"),
    )
    groups = group_offers_into_variants([off_16, off_16_pro], category="smartphones")
    assert len(groups) == 2, "iPhone 16 and 16 Pro must not merge into the same variant"

    # 2. Galaxy S24 vs S24 Ultra vs S24+ must NEVER merge
    off_s24 = NormalizedOffer(
        offer_id="o3", store_id="s1", store_name="Store1", url="http://s1/3",
        source_title="Samsung Galaxy S24 256GB", price=74999,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=utcnow(),
        specs=NormalizedSpecs(brand="Samsung", model="s24", storage="256GB", product_type="smartphone"),
    )
    off_s24_plus = NormalizedOffer(
        offer_id="o4", store_id="s2", store_name="Store2", url="http://s2/4",
        source_title="Samsung Galaxy S24 Plus 256GB", price=89999,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=utcnow(),
        specs=NormalizedSpecs(brand="Samsung", model="s24-plus", storage="256GB", product_type="smartphone"),
    )
    off_s24_ultra = NormalizedOffer(
        offer_id="o5", store_id="s3", store_name="Store3", url="http://s3/5",
        source_title="Samsung Galaxy S24 Ultra 256GB", price=129999,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=utcnow(),
        specs=NormalizedSpecs(brand="Samsung", model="s24-ultra", storage="256GB", product_type="smartphone"),
    )
    groups_s24 = group_offers_into_variants([off_s24, off_s24_plus, off_s24_ultra], category="smartphones")
    assert len(groups_s24) == 3, "S24, S24+, and S24 Ultra must remain separate variants"

    # 3. CPU difference (Core i5 vs Core i7) must never merge
    off_i5 = NormalizedOffer(
        offer_id="o6", store_id="s1", store_name="Store1", url="http://s1/6",
        source_title="Dell Inspiron 15 Core i5 16GB 512GB", price=55000,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=utcnow(),
        specs=NormalizedSpecs(brand="Dell", model="inspiron-15", cpu="Core i5", ram="16GB", storage="512GB", product_type="laptop"),
    )
    off_i7 = NormalizedOffer(
        offer_id="o7", store_id="s2", store_name="Store2", url="http://s2/7",
        source_title="Dell Inspiron 15 Core i7 16GB 512GB", price=68000,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=utcnow(),
        specs=NormalizedSpecs(brand="Dell", model="inspiron-15", cpu="Core i7", ram="16GB", storage="512GB", product_type="laptop"),
    )
    groups_cpu = group_offers_into_variants([off_i5, off_i7], category="laptops")
    assert len(groups_cpu) == 2, "Core i5 and Core i7 variants must never merge"

    # 4. Screen size difference (14\" vs 15.6\") must never merge
    off_14 = NormalizedOffer(
        offer_id="o8", store_id="s1", store_name="Store1", url="http://s1/8",
        source_title="Lenovo Yoga 14 inch", price=75000,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=utcnow(),
        specs=NormalizedSpecs(brand="Lenovo", model="yoga", screen_size='14"', product_type="laptop"),
    )
    off_15 = NormalizedOffer(
        offer_id="o9", store_id="s2", store_name="Store2", url="http://s2/9",
        source_title="Lenovo Yoga 15.6 inch", price=78000,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=utcnow(),
        specs=NormalizedSpecs(brand="Lenovo", model="yoga", screen_size='15.6"', product_type="laptop"),
    )
    groups_screen = group_offers_into_variants([off_14, off_15], category="laptops")
    assert len(groups_screen) == 2, '14" and 15.6" screen variants must never merge'


# ---------------------------------------------------------------------------
# S2.6 Deterministic Brand Extraction across PYTHONHASHSEED
# ---------------------------------------------------------------------------

def test_stage2_brand_determinism_across_hash_seeds():
    code = """
import sys
from app.normalize import normalize_brand

titles = [
    "Apple iPhone 16 Black",
    "Samsung Galaxy S24 Ultra",
    "Sony WH-1000XM5 Wireless Headphones",
    "Dell XPS 13 Core i7 Laptop",
    "HP Pavilion 15 Gaming Laptop",
    "Lenovo ThinkPad X1 Carbon",
    "Asus ROG Zephyrus G14",
    "Acer Predator Helios 16",
    "Xiaomi Redmi Note 13 Pro",
    "OnePlus 12 5G Smartphone",
]
results = [normalize_brand(t) for t in titles]
print(",".join(str(r) for r in results))
"""
    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    env0 = os.environ.copy()
    env0["PYTHONHASHSEED"] = "0"
    env0["PYTHONPATH"] = backend_dir + (os.pathsep + env0["PYTHONPATH"] if "PYTHONPATH" in env0 else "")
    p0 = subprocess.run([sys.executable, "-c", code], env=env0, capture_output=True, text=True, check=True)
    out0 = p0.stdout.strip()

    env42 = os.environ.copy()
    env42["PYTHONHASHSEED"] = "42"
    env42["PYTHONPATH"] = backend_dir + (os.pathsep + env42["PYTHONPATH"] if "PYTHONPATH" in env42 else "")
    p42 = subprocess.run([sys.executable, "-c", code], env=env42, capture_output=True, text=True, check=True)
    out42 = p42.stdout.strip()

    assert out0 == out42, f"Brand normalization must be strictly deterministic across PYTHONHASHSEED: {out0} vs {out42}"
