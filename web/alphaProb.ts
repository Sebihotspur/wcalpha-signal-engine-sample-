// ---------------------------------------------------------------------------
// Alpha-adjusted win probability — the single canonical probability calc.
// Used everywhere a match prediction is shown (matchups, live, bracket),
// so the site never shows two disagreeing numbers for the same game again.
//
// This is the frontend (TypeScript) mirror of scripts/build_chained_alpha.py's
// sig_adjust() / calc_alpha_prob(). Same formula, kept in sync manually across
// the Python pipeline and this file — noted here because it's a real, live
// maintenance cost of running the same logic in two languages.
//
// Local type below stands in for the project's shared MatchupTeam type so
// this file reads standalone; in production it's imported from the app's
// data layer instead.
// ---------------------------------------------------------------------------

interface AlphaSignal {
  type: string;
  label?: string | null;
  confidence?: "HIGH" | "MED" | "LOW";
}

interface MatchupTeam {
  r32_pct: number;
  r16_pct: number;
  alpha_signals: AlphaSignal[];
}

export interface AlphaProb { base: number; adjusted: number; adjPP: number; }

export function calcAlphaProb(dataA: MatchupTeam, dataB: MatchupTeam): AlphaProb | null {
  const r32A = dataA.r32_pct, r16A = dataA.r16_pct;
  const r32B = dataB.r32_pct, r16B = dataB.r16_pct;
  if (!r32A || !r16A || !r32B || !r16B || r32A === 0 || r32B === 0) return null;

  const condA = r16A / r32A;
  const condB = r16B / r32B;
  const total = condA + condB;
  if (total === 0) return null;
  const base = condA / total;

  const sigAdjust = (signals: typeof dataA.alpha_signals, dir: 1 | -1): number => {
    let v = 0;
    for (const s of signals) {
      const hi = s.confidence === "HIGH";
      const med = s.confidence === "MED";
      if (s.type === "FINISHING_DISLOCATION") {
        if (s.label?.includes("UNDER-FINISH")) v += dir * (hi ? 0.07 : med ? 0.04 : 0.02);
        else if (s.label?.includes("OVER-FINISH")) v -= dir * (hi ? 0.07 : med ? 0.04 : 0.02);
      } else if (s.type === "HIDDEN_QUALITY") {
        v += dir * (hi ? 0.06 : 0.03);
      } else if (s.type === "PHYSICAL_EDGE") {
        v += dir * (hi ? 0.04 : 0.02);
      } else if (s.type === "PHYSICAL_DEFICIT") {
        v -= dir * (hi ? 0.04 : 0.02);
      } else if (s.type === "DEFENSIVE_LUCK_POSITIVE") {
        v += dir * 0.01;
      } else if (s.type === "DEFENSIVE_LUCK_NEGATIVE") {
        v -= dir * (hi ? 0.03 : 0.02);
      } else if (s.type === "SET_PIECE_WEAPON") {
        v += dir * 0.02;
      } else if (s.type === "WORK_RATE_INTENSITY") {
        // Smaller weight than PHYSICAL_EDGE/DEFICIT — this is a corroborating refinement
        // of the same underlying physical quality, not independent evidence.
        if (s.label?.includes("HIGH-INTENSITY")) v += dir * 0.02;
        else if (s.label?.includes("LOW-INTENSITY")) v -= dir * 0.02;
      } else if (s.type === "PACE_THREAT") {
        v += dir * 0.02;
      } else if (s.type === "SCHEDULE_VALIDATED") {
        v += dir * 0.03;
      } else if (s.type === "QUALITY_OPPONENT_DIP") {
        // Larger weight than most signals — this questions whether the base rating
        // itself (built from this team's aggregate numbers) is trustworthy at all.
        v -= dir * 0.04;
      } else if (s.type === "STYLE_EXPLOIT") {
        // Concrete, demonstrated weaknesses — all STYLE_EXPLOIT variants are framed
        // as "this can be exploited," so all are penalties, sized by how directly
        // evidenced they are (SP goals actually conceded > a press/shape inference).
        if (s.label?.includes("SET PIECE DEFENSIVE VULNERABILITY")) v -= dir * 0.03;
        else if (s.label?.includes("SET PIECE DEFENSIVE EXPOSURE")) v -= dir * 0.015;
        else if (s.label?.includes("HIGH PRESS, EXPOSED IN TRANSITION")) v -= dir * 0.015;
        else if (s.label?.includes("LOW DEFENSIVE INTENSITY")) v -= dir * 0.02;
        else if (s.label?.includes("VULNERABLE TO AERIAL DELIVERY")) v -= dir * 0.02;
      } else if (s.type === "AERIAL_THREAT") {
        v += dir * 0.02;
      } else if (s.type === "BALL_CARRYING_THREAT") {
        v += dir * 0.02;
      } else if (s.type === "DEFENSIVE_ACTIVITY") {
        v += dir * 0.02;
      } else if (s.type === "LINE_BREAK_EFFICIENCY") {
        v += dir * 0.02;
      }
      // SCHEDULE_UNTESTED is an uncertainty flag, not a directional edge — no adjustment.
      // LINE_BREAK_ZONE_IDENTITY, CROSS_DELIVERY_IDENTITY: describe HOW a team plays,
      // not whether it's good — no evidence ties a style identity to better outcomes,
      // so scoring them would be an arbitrary weight dressed up as signal.
      // HIDDEN_FRAGILITY: near-total overlap with FINISHING_DISLOCATION OVER-FINISHED
      // (same goals-vs-xG data, stricter threshold) — scoring both double-counts it.
      // Not yet a signal at all: blocks/clearances (directionally ambiguous — could
      // mean resilience or being pinned back, needs a possession/shots-against
      // control) and tackles_won (data quality issue — every R32 team currently
      // shows exactly 0, a parsing bug, not real data).
    }
    return v;
  };

  const rawAdj = sigAdjust(dataA.alpha_signals, 1) + sigAdjust(dataB.alpha_signals, -1);
  const clampedAdj = Math.max(-0.15, Math.min(0.15, rawAdj));
  const adjusted = Math.max(0.10, Math.min(0.90, base + clampedAdj));
  return { base, adjusted, adjPP: Math.round(clampedAdj * 100) };
}
