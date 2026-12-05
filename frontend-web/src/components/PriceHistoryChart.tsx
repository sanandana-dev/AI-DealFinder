import React from "react";
import type { HistoryPoint } from "../api";

interface PriceHistoryChartProps {
  points: HistoryPoint[];
}

export const PriceHistoryChart: React.FC<PriceHistoryChartProps> = ({ points }) => {
  const valid = points.filter((p) => p.observed_at && Number.isFinite(p.price) && p.price > 0);
  if (valid.length < 2) {
    return (
      <div className="rounded-lg border border-stone-200 dark:border-stone-800 bg-stone-50 dark:bg-stone-900 p-4 text-sm text-stone-600 dark:text-stone-400">
        Not enough same-store price history yet to display a verified trend.
      </div>
    );
  }

  const prices = valid.map((p) => p.price);
  const minP = Math.min(...prices);
  const maxP = Math.max(...prices);
  const span = Math.max(1, maxP - minP);
  const w = 520;
  const h = 160;
  const padX = 24;
  const padY = 18;

  const coords = valid.map((p, idx) => {
    const x = padX + (idx / (valid.length - 1)) * (w - padX * 2);
    const y = h - padY - ((p.price - minP) / span) * (h - padY * 2);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });

  const formatDate = (iso: string) => {
    try {
      return new Date(iso).toLocaleDateString("en-IN", { month: "short", day: "numeric" });
    } catch {
      return iso;
    }
  };

  return (
    <div className="rounded-lg border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 p-4">
      <div className="flex items-center justify-between text-xs text-stone-500 dark:text-stone-400 mb-2">
        <span>Observed range: ₹{minP.toLocaleString("en-IN")} – ₹{maxP.toLocaleString("en-IN")}</span>
        <span>{valid.length} observations</span>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} className="w-full h-40" role="img" aria-label="Price history chart">
        <polyline
          fill="none"
          stroke="#0F766E"
          strokeWidth="2.5"
          points={coords.join(" ")}
        />
        <text x={padX} y={h - 2} fontSize="10" fill="currentColor" className="text-stone-500">
          {formatDate(valid[0].observed_at)}
        </text>
        <text x={w - padX} y={h - 2} fontSize="10" textAnchor="end" fill="currentColor" className="text-stone-500">
          {formatDate(valid[valid.length - 1].observed_at)}
        </text>
      </svg>
    </div>
  );
};
