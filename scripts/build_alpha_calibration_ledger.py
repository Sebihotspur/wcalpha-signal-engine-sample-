#!/usr/bin/env python3
"""
build_alpha_calibration_ledger.py

Does the alpha signal layer actually improve predictions, or just move
numbers around? This is the question the base-model calibration ledger
(build_live_calibration_ledger_v1.py) never asks — it grades the Monte
Carlo temperature, not the alpha adjustment on top of it.

Forward-looking only, by design. The base-model ledger can safely backtest
already-played matches because it freezes probabilities from a locked
pre-tournament strength file that never changes. Alpha signals are the
opposite — they change every time a new PDF is parsed, and we don't have
preserved point-in-time snapshots of what the signals looked like before
each already-played match. Reconstructing that retroactively without risk
of look-ahead bias would need a date-cutoff-parameterized re-extraction,
which is real future work, not something to fake here. So: every prediction
in this ledger is frozen the first time it's seen for a real, undecided
match — zero leakage risk, at the cost of starting from zero and only
accumulating one data point per remaining KO match this tournament (at most
~7: 4 QF + 2 SF + 1 Final). That's a genuinely small sample. Say so.

For each pending real matchup, freezes BOTH the base probability (r16/r32
survival ratio only, no alpha) and the alpha-adjusted probability, plus
which signals contributed. Once the match is decided, grades both against
the actual result and reports which one actually scored better — the
whole point.

Reads:  wcalpha-web/web_data/edge_board.json
        wcalpha-web/web_data/matchup_intelligence.json
        output/live/live_score_bracket_2026_06_13.json
Writes: output/live/alpha_calibration_ledger_v1.json
        output/live/alpha_calibration_ledger_v1.md
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EDGE_BOARD_PATH = os.path.join(ROOT, "wcalpha-web", "web_data", "edge_board.json")
MATCHUP_INTEL_PATH = os.path.join(ROOT, "wcalpha-web", "web_data", "matchup_intelligence.json")
OUT_JSON = os.path.join(ROOT, "output", "live", "alpha_calibration_ledger_v1.json")
OUT_MD = os.path.join(ROOT, "output", "live", "alpha_calibration_ledger_v1.md")
WEB_OUT_JSON = os.path.join(ROOT, "wcalpha-web", "web_data", "alpha_ledger.json")

SAMPLE_NOTE_GATE = 5  # informational only — ~7 KO matches exist all tournament, never a "real" gate


def find_bracket_path() -> str:
    matches = glob.glob(os.path.join(ROOT, "output", "live", "live_score_bracket_*.json"))
    if not matches:
        raise SystemExit("No live_score_bracket_*.json found")
    return sorted(matches)[-1]


# ---------------------------------------------------------------------------
# Same formula as apply_alpha_adjustment.py / build_chained_alpha.py / alphaProb.ts.
# ---------------------------------------------------------------------------
def sig_adjust(signals: list[dict], direction: int) -> tuple[float, list[str]]:
    v = 0.0
    contributors = []
    for s in signals:
        hi = s.get("confidence") == "HIGH"
        med = s.get("confidence") == "MED"
        t = s.get("type", "")
        label = s.get("label", "") or ""
        before = v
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
        if v != before:
            contributors.append(f"{t}:{label}")
    return v, contributors


def calc_probs(team_a: str, team_b: str, base_pct: dict, signals: dict):
    """Returns (base_prob_a, alpha_prob_a, contributors) or (None, None, []) if data missing."""
    a = base_pct.get(team_a)
    b = base_pct.get(team_b)
    if not a or not b:
        return None, None, []
    r32a, r16a = a["r32_pct"], a["r16_pct"]
    r32b, r16b = b["r32_pct"], b["r16_pct"]
    if not r32a or not r16a or not r32b or not r16b:
        return None, None, []
    cond_a = r16a / r32a
    cond_b = r16b / r32b
    total = cond_a + cond_b
    if total == 0:
        return None, None, []
    base = cond_a / total
    raw_a, contrib_a = sig_adjust(signals.get(team_a, []), 1)
    raw_b, contrib_b = sig_adjust(signals.get(team_b, []), -1)
    raw = raw_a + raw_b
    clamped = max(-0.15, min(0.15, raw))
    adjusted = max(0.10, min(0.90, base + clamped))
    return base, adjusted, contrib_a + contrib_b


def sha256_of(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:16]


def brier(prob_a: float, a_won: bool) -> float:
    target = 1.0 if a_won else 0.0
    return (prob_a - target) ** 2


def load_existing() -> dict[str, dict]:
    if not os.path.exists(OUT_JSON):
        return {}
    payload = json.loads(open(OUT_JSON).read())
    return {m["match_key"]: m for m in payload.get("matches", [])}


def main():
    with open(EDGE_BOARD_PATH) as f:
        eb = json.load(f)
    teams_list = eb["teams"] if isinstance(eb, dict) and "teams" in eb else eb

    with open(MATCHUP_INTEL_PATH) as f:
        mi = json.load(f)["teams"]

    bracket_path = find_bracket_path()
    with open(bracket_path) as f:
        bracket = json.load(f)["bracket"]

    base_pct = {
        t["team"]: {"r32_pct": t.get("r32_pct"), "r16_pct": t.get("r16_pct")}
        for t in teams_list
    }
    eliminated = {t["team"] for t in teams_list if t.get("eliminated")}
    signals = {t: mi.get(t, {}).get("alpha_signals", []) for t in base_pct}

    existing = load_existing()

    # Build a match index so we can check whether a match's participants are
    # REAL (both feeder matches already decided) rather than trusting team_a/
    # team_b directly — those fields are leftover pre-tournament placeholder
    # guesses for any SF/Final slot whose feeder match hasn't been played yet,
    # the exact stale-placeholder bug this project has hit before (see
    # build_chained_alpha.py's resolve()). A match only gets seeded once its
    # participants are no longer a guess.
    match_idx = {}
    for stage in ["r32", "r16", "qf", "sf", "final"]:
        for m in bracket.get(stage, []):
            match_idx[m["match_id"]] = m

    def participants_are_real(m: dict) -> bool:
        from_a, from_b = m.get("from_a"), m.get("from_b")
        if from_a is None or from_b is None:
            return True  # QF stage: team_a/team_b come from already-decided R16 results
        fa, fb = match_idx.get(from_a), match_idx.get(from_b)
        return bool(fa and fb and fa.get("winner") and fb.get("winner"))

    # Find every real, undecided KO match across qf/sf/final where both teams
    # are known (not stale placeholders) and neither is already eliminated.
    pending_matches = []
    for stage in ["qf", "sf", "final"]:
        for m in bracket.get(stage, []):
            if m.get("winner"):
                continue
            if not participants_are_real(m):
                continue
            ta, tb = m.get("team_a"), m.get("team_b")
            if not ta or not tb or ta in eliminated or tb in eliminated:
                continue
            pending_matches.append((stage.upper(), ta, tb, m["match_id"]))

    n_seeded_new = 0
    n_graded_new = 0
    for stage, team_a, team_b, match_id in pending_matches:
        match_key = f"{stage}-{team_a}-{team_b}"
        base_p, alpha_p, contributors = calc_probs(team_a, team_b, base_pct, signals)
        if base_p is None:
            continue

        if match_key not in existing:
            existing[match_key] = {
                "match_key": match_key,
                "match_id": match_id,
                "stage": stage,
                "team_a": team_a,
                "team_b": team_b,
                "base_prob_a": round(base_p, 6),
                "alpha_prob_a": round(alpha_p, 6),
                "contributing_signals": sorted(set(contributors)),
                "frozen_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                "input_hash": sha256_of({"a": base_pct.get(team_a), "b": base_pct.get(team_b),
                                          "sig_a": signals.get(team_a), "sig_b": signals.get(team_b)}),
                "graded": False,
                "actual_winner": None,
                "brier_base": None,
                "brier_alpha": None,
            }
            n_seeded_new += 1
        # else: leave the frozen prediction exactly as first recorded — never
        # revise it even if today's signals would give a different number.

    # Grade any seeded-but-ungraded match whose result is now known.
    all_matches_by_id = {}
    for stage in ["qf", "sf", "final"]:
        for m in bracket.get(stage, []):
            all_matches_by_id[m["match_id"]] = m

    for rec in existing.values():
        if rec["graded"]:
            continue
        m = all_matches_by_id.get(rec["match_id"])
        if not m or not m.get("winner"):
            continue
        winner = m["winner"]
        if winner not in (rec["team_a"], rec["team_b"]):
            continue  # shouldn't happen, but don't grade garbage
        a_won = winner == rec["team_a"]
        rec["graded"] = True
        rec["actual_winner"] = winner
        rec["brier_base"] = round(brier(rec["base_prob_a"], a_won), 6)
        rec["brier_alpha"] = round(brier(rec["alpha_prob_a"], a_won), 6)
        n_graded_new += 1

    matches = sorted(existing.values(), key=lambda r: r["frozen_at"], reverse=True)
    graded = [m for m in matches if m["graded"]]
    n = len(graded)

    mean_base = round(sum(m["brier_base"] for m in graded) / n, 6) if n else None
    mean_alpha = round(sum(m["brier_alpha"] for m in graded) / n, 6) if n else None
    alpha_wins = sum(1 for m in graded if m["brier_alpha"] < m["brier_base"]) if n else 0
    base_wins = sum(1 for m in graded if m["brier_base"] < m["brier_alpha"]) if n else 0
    ties = n - alpha_wins - base_wins

    verdict = "INSUFFICIENT_SAMPLE"
    if n >= SAMPLE_NOTE_GATE:
        verdict = "ALPHA_IMPROVES" if mean_alpha < mean_base else "ALPHA_HURTS" if mean_alpha > mean_base else "NO_DIFFERENCE"

    payload = {
        "version": "alpha_calibration_ledger_v1",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "purpose": "Does the alpha signal layer actually improve on the base model's win probability, or just move numbers around? Forward-looking only — see script docstring for why this can't safely backtest already-played matches.",
        "methodology_note": "Every prediction is frozen the first time it's seen for a real, undecided match (base + alpha probability + which signals contributed), then graded once the match is decided. Never revised after freezing, so there is zero look-ahead risk — at the cost of small samples, since at most ~7 KO matches exist this entire tournament (4 QF + 2 SF + 1 Final).",
        "sample_note_gate": SAMPLE_NOTE_GATE,
        "max_possible_this_tournament": 7,
        "n_seeded_total": len(matches),
        "n_graded": n,
        "n_new_seeded_this_run": n_seeded_new,
        "n_new_graded_this_run": n_graded_new,
        "mean_brier_base": mean_base,
        "mean_brier_alpha": mean_alpha,
        "alpha_wins": alpha_wins,
        "base_wins": base_wins,
        "ties": ties,
        "verdict": verdict,
        "verdict_note": (
            "Fewer than the informational sample note gate — read the individual matches, not the aggregate."
            if verdict == "INSUFFICIENT_SAMPLE"
            else "Even at the gate, this is a small sample for one tournament — a directional read, not a statistically confident one."
        ),
        "matches": matches,
    }

    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    with open(OUT_JSON, "w") as f:
        json.dump(payload, f, indent=2)
    with open(WEB_OUT_JSON, "w") as f:
        json.dump(payload, f, indent=2)

    lines = [
        "# Alpha Calibration Ledger V1",
        "",
        "Does the alpha signal layer actually beat the base model, or just move numbers around?",
        "Forward-looking only — see script docstring for why already-played matches can't be safely backtested.",
        "",
        f"Generated: `{payload['generated_at']}`",
        "",
        f"- Seeded: `{payload['n_seeded_total']}` (max possible this tournament: `{payload['max_possible_this_tournament']}`)",
        f"- Graded: `{payload['n_graded']}`",
        f"- Mean Brier — base: `{mean_base}`  alpha: `{mean_alpha}`",
        f"- Alpha wins: `{alpha_wins}`  Base wins: `{base_wins}`  Ties: `{ties}`",
        f"- Verdict: `{verdict}` — {payload['verdict_note']}",
        "",
        "## Matches",
        "",
        "| Match | Stage | Base P(A) | Alpha P(A) | Result | Brier Base | Brier Alpha | Better |",
        "|---|---|---:|---:|---|---:|---:|---|",
    ]
    for m in matches:
        if m["graded"]:
            better = "alpha" if m["brier_alpha"] < m["brier_base"] else "base" if m["brier_base"] < m["brier_alpha"] else "tie"
            result = f"{m['actual_winner']} won"
            ba, aa = m["brier_base"], m["brier_alpha"]
        else:
            better, result, ba, aa = "—", "pending", "—", "—"
        lines.append(
            f"| {m['team_a']} v {m['team_b']} | {m['stage']} | {m['base_prob_a']:.3f} | {m['alpha_prob_a']:.3f} | "
            f"{result} | {ba} | {aa} | {better} |"
        )
    with open(OUT_MD, "w") as f:
        f.write("\n".join(lines) + "\n")

    print(f"alpha_calibration_ledger: {n_seeded_new} newly seeded, {n_graded_new} newly graded, "
          f"{n} total graded — verdict {verdict}")


if __name__ == "__main__":
    main()
