import React from "react";
import type { VariantResult } from "../api";

interface ProductCardProps {
  item: VariantResult;
  onSelect: (item: VariantResult) => void;
}

const FALLBACK_IMG =
  "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='200' height='200' fill='%23e7e5e4'%3E%3Crect width='200' height='200'/%3E%3Ctext x='50%25' y='50%25' dominant-baseline='middle' text-anchor='middle' fill='%2378716c' font-family='sans-serif' font-size='14'%3ENo Image%3C/text%3E%3C/svg%3E";

export function formatRelativeChecked(iso?: string | null): string {
  if (!iso) return "Check time unknown";
  const ms = Date.now() - Date.parse(iso);
  if (!Number.isFinite(ms) || ms < 0) return "Recently checked";
  const mins = Math.floor(ms / 60_000);
  if (mins < 60) return `Checked ${Math.max(1, mins)}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `Checked ${hrs}h ago`;
  return `Checked ${Math.floor(hrs / 24)}d ago`;
}

export const ProductCard: React.FC<ProductCardProps> = ({ item, onSelect }) => {
  const best = item.best_offer;
  const price = best.offer.final_price;
  const mrp = best.offer.mrp && best.offer.mrp > price ? best.offer.mrp : null;
  const displayedDiscount = mrp ? Math.round(((mrp - price) / mrp) * 100) : null;
  const isInStock = best.offer.availability === "in_stock";

  return (
    <article className="rounded-lg border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 p-4 flex flex-col gap-3 transition-colors hover:border-teal-700">
      <button
        type="button"
        onClick={() => onSelect(item)}
        className="text-left flex flex-col gap-3 focus:outline-none focus-visible:ring-2 focus-visible:ring-teal-700 rounded"
      >
        <div className="h-44 w-full bg-white rounded flex items-center justify-center p-2 overflow-hidden">
          <img
            src={item.image_url || best.offer.image_url || FALLBACK_IMG}
            alt={item.canonical_title}
            onError={(e) => {
              (e.currentTarget as HTMLImageElement).src = FALLBACK_IMG;
            }}
            className="max-h-full max-w-full object-contain"
            loading="lazy"
          />
        </div>

        <h3 className="font-medium text-sm text-stone-900 dark:text-stone-100 line-clamp-2 min-h-[2.5rem]">
          {item.canonical_title}
        </h3>

        <div className="flex items-baseline gap-2 flex-wrap">
          <span className="text-lg font-semibold text-stone-900 dark:text-stone-50">
            ₹{price.toLocaleString("en-IN")}
          </span>
          {mrp && (
            <span className="text-xs text-stone-500 line-through">
              ₹{mrp.toLocaleString("en-IN")}
            </span>
          )}
          {displayedDiscount !== null && (
            <span className="text-xs font-medium text-stone-700 dark:text-stone-300 bg-stone-100 dark:bg-stone-800 px-1.5 py-0.5 rounded">
              {displayedDiscount}% off MRP (listed)
            </span>
          )}
        </div>

        <div className="flex items-center justify-between text-xs text-stone-600 dark:text-stone-400">
          <span>
            {best.offer.store_name}
            {best.offer.seller_name ? ` · ${best.offer.seller_name}` : ""}
          </span>
          <span className={isInStock ? "text-emerald-700 dark:text-emerald-400 font-medium" : "text-red-700 dark:text-red-400"}>
            {isInStock ? "In stock" : "Out of stock"}
          </span>
        </div>

        <div className="flex items-center justify-between text-xs text-stone-500 dark:text-stone-400 pt-2 border-t border-stone-100 dark:border-stone-800">
          <span>{item.total_offers} {item.total_offers === 1 ? "store" : "stores"}</span>
          <span>{formatRelativeChecked(best.offer.checked_at)}</span>
        </div>
      </button>
    </article>
  );
};
