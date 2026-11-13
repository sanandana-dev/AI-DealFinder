import sys
from pathlib import Path
backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.services.spec_extractor import extract_specs_from_product

sample_product = {
    "product_id": "test_phone_1",
    "title": "OnePlus 12 (Silky Black, 16GB RAM, 512GB Storage, 5400mAh Battery, 100W Fast Charging, 120Hz AMOLED, 50MP Camera, Snapdragon 8 Gen 3, 5G)",
    "brand": "OnePlus",
    "category": "smartphones",
    "storage": "512",
    "ram": "16",
    "color": "Silky Black",
}

specs = extract_specs_from_product(sample_product)
print(f"Extracted {len(specs)} specs from sample:")
for s in specs:
    print(f"  {s['spec_key']}: {s['spec_value']} {s['unit'] or ''} (conf={s['confidence']}, src={s['source']})")

assert any(s["spec_key"] == "battery_mah" and s["spec_value"] == "5400" for s in specs)
assert any(s["spec_key"] == "refresh_rate_hz" and s["spec_value"] == "120" for s in specs)
assert any(s["spec_key"] == "fast_charging_w" and s["spec_value"] == "100" for s in specs)
assert any(s["spec_key"] == "5g_support" for s in specs)
assert any(s["spec_key"] == "ram" and s["spec_value"] == "16" for s in specs)
assert any(s["spec_key"] == "storage" and s["spec_value"] == "512" for s in specs)
print("\nALL SPEC EXTRACTION ASSERTIONS PASSED!")

