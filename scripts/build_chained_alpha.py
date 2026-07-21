#!/usr/bin/env python3
"""
build_chained_alpha.py

Computes the "Full Path" championship probability for every alive team —
a fully recursive, round-by-round alpha-adjusted simulation of the rest of
the bracket, as opposed to the "Next Match" number (apply_alpha_adjustment.py)
which only adjusts a team's probability against their immediate next opponent
and carries that same ratio forward unchanged.

Both numbers are kept and shown side by side on the site — this script does
not replace anything, it adds a second, clearly-labeled column.

"Next Match" (existing alpha_champion_pct in edge_board.json):
    Trustworthy because it's about a real, scheduled opponent.

"Full Path" (chained_champion_pct, written by this script):
    More complete, but conditional on today's signals holding at full
    strength through every remaining hypothetical round. Labelled as such
    on the frontend — this script does not soften that assumption.

Method: walk the live bracket (QF -> SF -> Final) using from_a/from_b
match linkage rather than trusting team_a/team_b placeholder names at
SF/Final level (those are leftover pre-tournament simulation guesses
until the actual feeder match is decided). For each match, recursively
resolve the probability distribution of "who's actually playing here,
and with what probability", then combine with the alpha-adjusted
pairwise win probability for every possible pairing.

Reads:  wcalpha-web/web_data/edge_board.json       (r16_pct / r32_pct base ratios)
        wcalpha-web/web_data/matchup_intelligence.json  (alpha_signals per team)
        output/live/live_score_bracket_2026_06_13.json  (live bracket structure)
Writes: wcalpha-web/web_data/edge_board.json  (adds chained_champion_pct in place)
"""
from __future__ import annotations

import glob
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EDGE_BOARD_PATH = os.path.join(ROOT, "wcalpha-web", "web_data", "edge_board.json")
MATCHUP_INTEL_PATH = os.path.join(ROOT, "wcalpha-web", "web_data", "matchup_intelligence.json")


def find_bracket_path() -> str:
    matches = glob.glob(os.path.join(ROOT, "output", "live", "live_score_bracket_*.json"))
    if not matches:
        raise SystemExit("No live_score_bracket_*.json found")
    return sorted(matches)[-1]


# ---------------------------------------------------------------------------
# Alpha-adjusted pairwise win probability — same formula as wcalpha-web's
# src/lib/alphaProb.ts, apply_alpha_adjustment.py, and
# build_alpha_calibration_ledger.py. Kept in sync manually; if you change
# one, change all four.
# ---------------------------------------------------------------------------
def sig_adjust(signals: list[dict], direction: int) -> float:
    v = 0.0
    for s in signals:
        hi = s.get("confidence") == "HIGH"
        med = s.get("confidence") == "MED"
        t = s.get("type", "")
        label = s.get("label", "") or ""
        if t == "FINISHING_DISLOCATION":
            if "UNDER-FINISH" in label:
                v += direction * (0.07 if hi else 0.04 if med else 0.02)
            elif "OVER-FINISH" in label:
                v -= direction * (0.07 if hi else 0.04 if med else 0.02)
        elif t == "HIDDEN_QUALITY":
            v += direction * (0.06 if hi else 0.03)
        elif t == "PHYSICAL_EDGE":
            v += direction * (0.04 if hi else 0.02)
        elif t == "PHYSICAL_DEFICIT":
            v -= direction * (0.04 if hi else 0.02)
        elif t == "DEFENSIVE_LUCK_POSITIVE":
            v += direction * 0.01
        elif t == "DEFENSIVE_LUCK_NEGATIVE":
            v -= direction * (0.03 if hi else 0.02)
        elif t == "SET_PIECE_WEAPON":
            v += direction * 0.02
        elif t == "WORK_RATE_INTENSITY":
            if "HIGH-INTENSITY" in label:
                v += direction * 0.02
            elif "LOW-INTENSITY" in label:
                v -= direction * 0.02
        elif t == "PACE_THREAT":
            v += direction * 0.02
        elif t == "SCHEDULE_VALIDATED":
            v += direction * 0.03
        elif t == "QUALITY_OPPONENT_DIP":
            v -= direction * 0.04
        elif t == "STYLE_EXPLOIT":
            if "SET PIECE DEFENSIVE VULNERABILITY" in label:
                v -= direction * 0.03
            elif "SET PIECE DEFENSIVE EXPOSURE" in label:
                v -= direction * 0.015
            elif "HIGH PRESS, EXPOSED IN TRANSITION" in label:
                v -= direction * 0.015
            elif "LOW DEFENSIVE INTENSITY" in label:
                v -= direction * 0.02
            elif "VULNERABLE TO AERIAL DELIVERY" in label:
                v -= direction * 0.02
        elif t == "AERIAL_THREAT":
            v += direction * 0.02
        elif t == "BALL_CARRYING_THREAT":
            v += direction * 0.02
        elif t == "DEFENSIVE_ACTIVITY":
            v += direction * 0.02
        elif t == "LINE_BREAK_EFFICIENCY":
            v += direction * 0.02
        # SCHEDULE_UNTESTED: uncertainty flag only, no adjustment.
        # LINE_BREAK_ZONE_IDENTITY, CROSS_DELIVERY_IDENTITY, HIDDEN_FRAGILITY:
        # deliberately unscored — see apply_alpha_adjustment.py for why.
    return v


def calc_alpha_prob(team_a: str, team_b: str, base_pct: dict, signals: dict) -> float | None:
    """Returns P(team_a wins) using the alpha-adjusted formula. None if data missing."""
    a = base_pct.get(team_a)
    b = base_pct.get(team_b)
    if not a or not b:
        return None
    r32a, r16a = a["r32_pct"], a["r16_pct"]
    r32b, r16b = b["r32_pct"], b["r16_pct"]
    if not r32a or not r16a or not r32b or not r16b:
        return None
    cond_a = r16a / r32a
    cond_b = r16b / r32b
    total = cond_a + cond_b
    if total == 0:
        return None
    base = cond_a / total
    raw = sig_adjust(signals.get(team_a, []), 1) + sig_adjust(signals.get(team_b, []), -1)
    clamped = max(-0.15, min(0.15, raw))
    return max(0.10, min(0.90, base + clamped))


# ---------------------------------------------------------------------------
# Recursive bracket resolution
# ---------------------------------------------------------------------------
def build_match_index(bracket: dict) -> dict:
    idx = {}
    for stage in ["r32", "r16", "qf", "sf", "final"]:
        for m in bracket.get(stage, []):
            idx[m["match_id"]] = m
    return idx


def resolve(match_id: int, match_idx: dict, calc_fn) -> dict[str, float]:
    """Returns {team: probability of winning this match (i.e. advancing past it)}."""
    m = match_idx[match_id]

    # Already decided — no distribution, just the confirmed winner.
    if m.get("winner"):
        return {m["winner"]: 1.0}

    from_a, from_b = m.get("from_a"), m.get("from_b")

    # Base case: no feeder matches (or feeders already fully decided AND this
    # match's real team_a/team_b are known) — this is the case for the QF
    # round right now, where team_a/team_b are the real, confirmed teams.
    if from_a is None or from_b is None:
        ta, tb = m.get("team_a"), m.get("team_b")
        pool_a = {ta: 1.0} if ta else {}
        pool_b = {tb: 1.0} if tb else {}
    else:
        pool_a = resolve(from_a, match_idx, calc_fn)
        pool_b = resolve(from_b, match_idx, calc_fn)

    result: dict[str, float] = {}
    for x, px in pool_a.items():
        win_total = 0.0
        for y, py in pool_b.items():
            p_xy = calc_fn(x, y)
            if p_xy is None:
                p_xy = 0.5  # no signal data — coinflip fallback, should be rare
            win_total += py * p_xy
        result[x] = result.get(x, 0.0) + px * win_total
    for y, py in pool_b.items():
        win_total = 0.0
        for x, px in pool_a.items():
            p_yx = calc_fn(y, x)
            if p_yx is None:
                p_yx = 0.5
            win_total += px * p_yx
        result[y] = result.get(y, 0.0) + py * win_total
    return result


def main():
    with open(EDGE_BOARD_PATH) as f:
        eb = json.load(f)
    teams_list = eb["teams"] if isinstance(eb, dict) and "teams" in eb else eb

    with open(MATCHUP_INTEL_PATH) as f:
        mi = json.load(f)["teams"]

    bracket_path = find_bracket_path()
    with open(bracket_path) as f:
        bracket = json.load(f)["bracket"]

    match_idx = build_match_index(bracket)

    base_pct = {
        t["team"]: {"r32_pct": t.get("r32_pct"), "r16_pct": t.get("r16_pct")}
        for t in teams_list
    }
    signals = {t: mi.get(t, {}).get("alpha_signals", []) for t in base_pct}

    def calc_fn(a, b):
        return calc_alpha_prob(a, b, base_pct, signals)

    # Find the final match (the one and only "final" stage entry).
    final_matches = bracket.get("final", [])
    if not final_matches:
        raise SystemExit("No final match found in bracket — nothing to chain.")
    final_match_id = final_matches[0]["match_id"]

    champion_probs = resolve(final_match_id, match_idx, calc_fn)
    total = sum(champion_probs.values())
    if total > 0:
        champion_probs = {t: v / total * 100.0 for t, v in champion_probs.items()}

    # Also chain the intermediate stages so the Board's SF%/Final% bars are
    # internally consistent with the Title% (Full Path) number, instead of
    # mixing chained Title with one-hop-only SF/Final (apply_alpha_adjustment.py).
    # chained_sf_pct  = P(reach SF)    = resolve each QF match directly.
    # chained_final_pct = P(reach Final) = resolve each SF match (recurses through QF).
    reach_sf: dict[str, float] = {}
    for m in bracket.get("qf", []):
        reach_sf.update(resolve(m["match_id"], match_idx, calc_fn))

    reach_final: dict[str, float] = {}
    for m in bracket.get("sf", []):
        reach_final.update(resolve(m["match_id"], match_idx, calc_fn))

    n_written = 0
    for t in teams_list:
        name = t["team"]
        if t.get("eliminated"):
            t["chained_champion_pct"] = 0.0
            t["chained_sf_pct"] = 0.0
            t["chained_final_pct"] = 0.0
        elif name in champion_probs:
            t["chained_champion_pct"] = round(champion_probs[name], 3)
            t["chained_sf_pct"] = round(reach_sf.get(name, 0.0) * 100.0, 3) if name in reach_sf else None
            t["chained_final_pct"] = round(reach_final.get(name, 0.0) * 100.0, 3) if name in reach_final else None
            n_written += 1
        else:
            t["chained_champion_pct"] = None
            t["chained_sf_pct"] = None
            t["chained_final_pct"] = None

    with open(EDGE_BOARD_PATH, "w") as f:
        json.dump(eb, f, indent=2)

    print(f"build_chained_alpha: wrote chained_champion_pct for {n_written} alive teams")
    for name, pct in sorted(champion_probs.items(), key=lambda kv: -kv[1]):
        print(f"  {name:15s} {pct:5.1f}%")


if __name__ == "__main__":
    main()
