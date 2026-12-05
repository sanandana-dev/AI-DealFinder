import type { HistoryStats, PricePoint } from "./types.js";

export function computePercentile(values: number[], percentile: number): number {
  if (values.length === 0) return 0;
  const s = [...values].sort((a, b) => a - b);
  const k = (s.length - 1) * (percentile / 100.0);
  const f = Math.floor(k);
  const c = Math.min(f + 1, s.length - 1);
  const d = k - f;
  return Math.round((s[f] + d * (s[c] - s[f])) * 100) / 100;
}

export function computeHistoryStats(points: PricePoint[]): HistoryStats {
  if (points.length === 0) {
    return {
      sufficient: false,
      daysOfData: 0,
      observedDays: 0,
      observationCount: 0,
      avg30d: null,
      avg90d: null,
      low90d: null,
      high90d: null,
      median90d: null,
      q1_90d: null,
      q3_90d: null,
      trend: "insufficient_data",
      volatility: 0,
    };
  }

  const dayMap = new Map<string, number[]>();
  for (const p of points) {
    const day = p.observedAt.toISOString().slice(0, 10);
    const list = dayMap.get(day) || [];
    list.push(p.price);
    dayMap.set(day, list);
  }

  const sortedDays = [...dayMap.keys()].sort();
  const obsDays = sortedDays.length;
  const firstMs = Date.parse(sortedDays[0]);
  const lastMs = Date.parse(sortedDays[sortedDays.length - 1]);
  const spanDays = Math.max(1, Math.round((lastMs - firstMs) / 86400000));

  if (obsDays < 7 || points.length < 5) {
    return {
      sufficient: false,
      daysOfData: spanDays,
      observedDays: obsDays,
      observationCount: points.length,
      avg30d: null,
      avg90d: null,
      low90d: null,
      high90d: null,
      median90d: null,
      q1_90d: null,
      q3_90d: null,
      trend: "insufficient_data",
      volatility: 0,
    };
  }

  const dailyAvgs = sortedDays.map((d) => {
    const arr = dayMap.get(d)!;
    return arr.reduce((a, b) => a + b, 0) / arr.length;
  });

  const avg90 = Math.round((dailyAvgs.reduce((a, b) => a + b, 0) / dailyAvgs.length) * 100) / 100;
  const recent30 = dailyAvgs.slice(-30);
  const avg30 = Math.round((recent30.reduce((a, b) => a + b, 0) / recent30.length) * 100) / 100;
  const low90 = Math.min(...dailyAvgs);
  const high90 = Math.max(...dailyAvgs);
  const median90 = computePercentile(dailyAvgs, 50);
  const q1_90 = computePercentile(dailyAvgs, 25);
  const q3_90 = computePercentile(dailyAvgs, 75);

  let trend: HistoryStats["trend"] = "flat";
  if (recent30.length >= 4) {
    const half = Math.floor(recent30.length / 2);
    const firstHalf = recent30.slice(0, half).reduce((a, b) => a + b, 0) / half;
    const secondHalf = recent30.slice(half).reduce((a, b) => a + b, 0) / (recent30.length - half);
    const deltaPct = ((secondHalf - firstHalf) / firstHalf) * 100;
    if (deltaPct <= -2.0) trend = "falling";
    else if (deltaPct >= 2.0) trend = "rising";
  }

  return {
    sufficient: true,
    daysOfData: spanDays,
    observedDays: obsDays,
    observationCount: points.length,
    avg30d: avg30,
    avg90d: avg90,
    low90d: low90,
    high90d: high90,
    median90d: median90,
    q1_90d: q1_90,
    q3_90d: q3_90,
    trend,
    volatility: 0,
  };
}
