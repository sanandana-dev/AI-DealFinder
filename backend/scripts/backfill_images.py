"""
DealFinder - Standalone Admin Script: Backfill Real Retailer Product Images

Finds all existing deals in dealfinder.db where image_url is missing/null,
fetches the product page, extracts the authentic product image using
RetailerImageExtractor (JSON-LD -> og:image -> twitter:image -> selectors),
validates the image URL, and safely updates the database.
"""
import asyncio
import logging
import sys
from pathlib import Path

# Ensure backend root is on sys.path
backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app import db
from app.services.image_extractor import backfill_deals_images

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)

logger = logging.getLogger("backfill_images")


async def main():
    logger.info("Starting DealFinder image backfill process...")
    db.init_db()

    stats_before = db.get_deal_image_stats()
    logger.info(
        "Deals overview: Total=%s, With Images=%s, Missing Images=%s",
        stats_before["total_deals"],
        stats_before["with_image"],
        stats_before["missing_image"],
    )

    if stats_before["missing_image"] == 0:
        logger.info("All deals already have valid images. Nothing to backfill.")
        return

    result = await backfill_deals_images(batch_size=100)
    logger.info("Backfill Result: %s", result)

    stats_after = db.get_deal_image_stats()
    logger.info(
        "Updated Deals overview: Total=%s, With Images=%s, Missing Images=%s",
        stats_after["total_deals"],
        stats_after["with_image"],
        stats_after["missing_image"],
    )


if __name__ == "__main__":
    asyncio.run(main())
