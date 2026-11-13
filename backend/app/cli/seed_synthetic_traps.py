"""
app.cli.seed_synthetic_traps
CLI utility to seed isolated synthetic price trap test scenarios.

Usage:
    python -m app.cli.seed_synthetic_traps
"""
from __future__ import annotations

import json
from app.services.dataset_bootstrap import seed_synthetic_traps


def main():
    print("[*] Seeding 50 isolated synthetic price trap scenarios for UI demo and evaluation...")
    res = seed_synthetic_traps()
    print("[+] Synthetic traps seeded successfully:")
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()

