import React from "react";
import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { PriceHistoryChart } from "../src/components/PriceHistoryChart";
import { ProductCard } from "../src/components/ProductCard";
import type { VariantResult } from "../src/api";

describe("Phase 9 — Responsive Web Components", () => {
  it("renders ProductCard with seller, store count, and listed discount distinction", () => {
    const item: VariantResult = {
      variant_key: "iphone-16-128gb",
      canonical_title: "Apple iPhone 16 (128GB)",
      total_offers: 2,
      best_offer: {
        verdict: "INSUFFICIENT_DATA",
        offer: {
          store_id: "amazon_in",
          store_name: "Amazon.in",
          url: "https://www.amazon.in/dp/B01",
          final_price: 69999,
          mrp: 79900,
          availability: "in_stock",
          seller_name: "Appario Retail",
          checked_at: new Date().toISOString(),
        },
      },
      all_offers: [],
    };
    render(<ProductCard item={item} onSelect={() => {}} />);
    expect(screen.getByText("Apple iPhone 16 (128GB)")).toBeInTheDocument();
    expect(screen.getByText("₹69,999")).toBeInTheDocument();
    expect(screen.getByText(/Appario Retail/)).toBeInTheDocument();
    expect(screen.getByText(/off MRP \(listed\)/)).toBeInTheDocument();
  });

  it("renders PriceHistoryChart using observed_at and shows honest empty state when <2 points", () => {
    const { rerender } = render(<PriceHistoryChart points={[]} />);
    expect(screen.getByText(/Not enough same-store price history yet/i)).toBeInTheDocument();

    rerender(
      <PriceHistoryChart
        points={[
          { observed_at: "2026-10-01T00:00:00Z", price: 72000 },
          { observed_at: "2026-10-15T00:00:00Z", price: 69999 },
        ]}
      />
    );
    expect(screen.getByRole("img", { name: "Price history chart" })).toBeInTheDocument();
    expect(screen.getByText(/2 observations/)).toBeInTheDocument();
  });
});
