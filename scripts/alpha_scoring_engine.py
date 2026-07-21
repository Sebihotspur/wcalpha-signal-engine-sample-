#!/usr/bin/env python3
"""WC 2026 Polymarket Alpha Model core scoring engine.

Pure calculation engine. No network calls.
Only CONFIRMED and CALCULATED metrics feed the model.
"""

from __future__ import annotations

import statistics
import json
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Optional


ROOT = Path(__file__).resolve().parents[1]


def load_league_quality() -> tuple[dict[str, float], float, str]:
    path = ROOT / "config" / "league_quality_v3.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {key: float(value) for key, value in payload["tiers"].items()}, float(payload["default"]), payload["version"]


LEAGUE_QUALITY, DEFAULT_LEAGUE_QUALITY, LEAGUE_QUALITY_VERSION = load_league_quality()

POSITION_WEIGHT = {
    "FW": 2.5,
    "CM": 2.2,
    "LB": 1.2,
    "RB": 1.2,
    "CB": 1.3,
    "GK": 0.75,
}

ROLE_WEIGHT = {
    "starter": 1.0,
    "rotation": 0.65,
    "squad": 0.4,
}

MINUTES_WEIGHT_BANDS = (
    (1700, 1.00),
    (1200, 0.92),
    (700, 0.84),
    (0, 0.76),
)

ATTACKER_WEIGHTS = {
    "npg90": 3.0,
    "xg90": 2.8,
    "sca90": 2.5,
    "axa90": 2.2,
    "bt90": 2.0,
    "sot90": 1.8,
    "kp90": 1.6,
    "drib90": 1.4,
    "pc90": 1.2,
    "press90": 1.0,
}

MIDFIELDER_WEIGHTS = {
    "gd": 3.0,
    "pressres": 2.8,
    "xakp90": 2.5,
    "pf3": 2.2,
    "tb90": 2.0,
    "lb90": 1.8,
    "disc": 1.6,
    "aer": 1.4,
    "gxg90": 1.2,
    "avail": 1.0,
}

DEFENDER_WEIGHTS = {
    "err": 3.0,
    "v1v1": 2.8,
    "aer": 2.5,
    "int90": 2.2,
    "gnd": 2.0,
    "drp": 1.8,
    "pace": 1.5,
    "clrblk": 1.3,
    "passpct": 1.2,
    "vers": 1.0,
}

GK_WEIGHTS = {
    "savepct": 3.0,
    "gprevented90": 2.8,
    "err": 2.5,
    "dist": 1.4,
    "avail": 1.0,
}

INVERTED_BY_GROUP = {
    "FW": set(),
    "CM": {"pressres", "disc"},
    "CB": {"err", "drp"},
    "FB": {"err", "drp"},
    "GK": {"err"},
}


class Confidence(Enum):
    CONFIRMED = "confirmed"
    CALCULATED = "calculated"
    ESTIMATED = "estimated"


@dataclass
class Metric:
    value: float
    source: str
    confidence: Confidence

    def is_usable(self) -> bool:
        return self.confidence != Confidence.ESTIMATED


@dataclass
class AttackerStats:
    npg90: Optional[Metric] = None
    xg90: Optional[Metric] = None
    sca90: Optional[Metric] = None
    axa90: Optional[Metric] = None
    bt90: Optional[Metric] = None
    sot90: Optional[Metric] = None
    kp90: Optional[Metric] = None
    drib90: Optional[Metric] = None
    pc90: Optional[Metric] = None
    press90: Optional[Metric] = None


@dataclass
class MidfielderStats:
    gd: Optional[Metric] = None
    pressres: Optional[Metric] = None
    xakp90: Optional[Metric] = None
    pf3: Optional[Metric] = None
    tb90: Optional[Metric] = None
    lb90: Optional[Metric] = None
    disc: Optional[Metric] = None
    aer: Optional[Metric] = None
    gxg90: Optional[Metric] = None
    avail: Optional[Metric] = None


@dataclass
class DefenderStats:
    err: Optional[Metric] = None
    v1v1: Optional[Metric] = None
    aer: Optional[Metric] = None
    int90: Optional[Metric] = None
    gnd: Optional[Metric] = None
    drp: Optional[Metric] = None
    pace: Optional[Metric] = None
    clrblk: Optional[Metric] = None
    passpct: Optional[Metric] = None
    vers: Optional[Metric] = None


@dataclass
class GoalkeeperStats:
    savepct: Optional[Metric] = None
    gprevented90: Optional[Metric] = None
    err: Optional[Metric] = None
    dist: Optional[Metric] = None
    avail: Optional[Metric] = None


@dataclass
class Player:
    name: str
    short: str
    pos: str
    club: str
    league: str
    age: int
    mins: int
    role: str
    stats: object
    league_source: str = "unknown"
    league_note: str = ""
    note: str = ""
    injured: bool = False
    injury_note: str = ""

    @property
    def lq(self) -> float:
        return LEAGUE_QUALITY.get(self.league, DEFAULT_LEAGUE_QUALITY)

    @property
    def pos_weight(self) -> float:
        return POSITION_WEIGHT.get(self.pos, 1.0)

    @property
    def role_weight(self) -> float:
        return ROLE_WEIGHT.get(self.role, 0.4)

    @property
    def minutes_weight(self) -> float:
        for threshold, weight in MINUTES_WEIGHT_BANDS:
            if self.mins >= threshold:
                return weight
        return 0.76


def C(value: float, source: str) -> Metric:
    return Metric(float(value), source, Confidence.CONFIRMED)


def D(value: float, source: str) -> Metric:
    return Metric(float(value), source, Confidence.CALCULATED)


def E(value: float, source: str = "estimated") -> Metric:
    return Metric(float(value), source, Confidence.ESTIMATED)


def scoring_pos(pos: str) -> str:
    return "FB" if pos in ("LB", "RB") else pos


def weights_for_pos(spos: str) -> dict[str, float] | None:
    if spos == "FW":
        return ATTACKER_WEIGHTS
    if spos == "CM":
        return MIDFIELDER_WEIGHTS
    if spos in ("CB", "FB"):
        return DEFENDER_WEIGHTS
    if spos == "GK":
        return GK_WEIGHTS
    return None


def coverage_reliability_weight(coverage_pct: float, composite_z: float) -> float:
    """Dampen fragile positive reads from thin metric coverage.

    Low-coverage players are already excluded from team aggregation. This keeps
    the displayed player score honest too, so two-metric per-90 spikes do not
    look like elite all-around tournament signals.
    """
    if composite_z <= 0 or coverage_pct >= 60:
        return 1.0
    return max(0.35, coverage_pct / 60.0)


def score_player_confirmed(player: Player, population: list[Player], min_pop: int = 2) -> Optional[dict]:
    """Score a player using confirmed/calculated metrics only vs WC-field peers."""
    spos = scoring_pos(player.pos)
    weights = weights_for_pos(spos)
    if not weights:
        return None

    pop = [p for p in population if scoring_pos(p.pos) == spos]
    inverted = INVERTED_BY_GROUP.get(spos, set())
    metric_scores = {}
    weighted_sum = 0.0
    total_weight = 0.0
    confirmed = 0

    for key, weight in weights.items():
        m = getattr(player.stats, key, None)
        if not m or not m.is_usable():
            metric_scores[key] = {"z": None, "confidence": "missing", "weight": weight}
            continue

        sign = -1 if key in inverted else 1
        pval = sign * m.value * player.lq
        pop_vals = []
        for peer in pop:
            pm = getattr(peer.stats, key, None)
            if pm and pm.is_usable():
                pop_vals.append(sign * pm.value * peer.lq)

        if len(pop_vals) < min_pop:
            metric_scores[key] = {"z": None, "confidence": "insufficient_pop", "raw": m.value, "weight": weight}
            continue

        mean = statistics.mean(pop_vals)
        sd = statistics.stdev(pop_vals) if len(pop_vals) > 1 else 1.0
        z = 0.0 if sd < 0.001 else max(-3.0, min(3.0, (pval - mean) / sd))

        metric_scores[key] = {
            "z": round(z, 3),
            "raw": m.value,
            "source": m.source,
            "confidence": m.confidence.value,
            "weight": weight,
        }
        weighted_sum += z * weight
        total_weight += weight
        confirmed += 1

    if total_weight == 0:
        return None

    coverage = confirmed / len(weights) * 100
    composite_z = weighted_sum / total_weight
    coverage_weight = coverage_reliability_weight(coverage, composite_z)
    adjusted_composite_z = composite_z * player.minutes_weight * coverage_weight

    return {
        "player": player.name,
        "short": player.short,
        "pos": player.pos,
        "scoring_pos": spos,
        "club": player.club,
        "league": player.league,
        "league_source": player.league_source,
        "league_note": player.league_note,
        "lq": player.lq,
        "role": player.role,
        "tactical_role": player.note,
        "composite_z": round(composite_z, 3),
        "adjusted_composite_z": round(adjusted_composite_z, 3),
        "confirmed_metrics": confirmed,
        "total_metrics": len(weights),
        "coverage_pct": round(coverage, 1),
        "quality": "HIGH" if coverage >= 80 else "MEDIUM" if coverage >= 60 else "LOW",
        "pos_weight": player.pos_weight,
        "role_weight": player.role_weight,
        "minutes": player.mins,
        "minutes_weight": player.minutes_weight,
        "coverage_weight": round(coverage_weight, 3),
        "metrics": metric_scores,
    }


def score_team_confirmed(team_name: str, squad: list[Player], wc_field: list[Player]) -> dict:
    """Score a full team using confirmed/calculated metrics only vs WC-field population."""
    player_results = [
        result
        for player in squad
        if not player.injured
        for result in [score_player_confirmed(player, wc_field)]
        if result
    ]
    # Keep low-coverage players visible in the report, but do not allow a
    # thin metric sample to move the team grade.
    valid = [
        r
        for r in player_results
        if r["composite_z"] is not None and r["quality"] != "LOW"
    ]
    if not valid:
        return {"team": team_name, "team_z": None, "error": "No scoreable players"}

    weighted_sum = sum(
        r["composite_z"] * r["pos_weight"] * r["role_weight"] * r["minutes_weight"]
        for r in valid
    )
    total_weight = sum(r["pos_weight"] * r["role_weight"] for r in valid)
    team_z = round(weighted_sum / total_weight, 3) if total_weight else None

    pos_avgs = {}
    for spos in sorted(set(r["scoring_pos"] for r in valid)):
        group = [r["adjusted_composite_z"] for r in valid if r["scoring_pos"] == spos]
        if group:
            pos_avgs[spos] = round(sum(group) / len(group), 3)

    avg_coverage = sum(r["coverage_pct"] for r in player_results) / len(player_results) if player_results else 0
    low_quality = sum(1 for r in player_results if r["quality"] == "LOW")

    return {
        "team": team_name,
        "team_z": team_z,
        "player_count": len(valid),
        "avg_coverage_pct": round(avg_coverage, 1),
        "low_quality_players": low_quality,
        "position_averages": pos_avgs,
        "players": sorted(
            player_results,
            key=lambda x: x["pos_weight"] * x["role_weight"] * x["minutes_weight"] * (x["composite_z"] or 0),
            reverse=True,
        ),
    }


def audit_data_gaps(team_name: str, players: list[Player]) -> dict:
    gaps = []
    confirmed_total = 0
    missing_total = 0

    for player in players:
        weights = weights_for_pos(scoring_pos(player.pos))
        if not weights:
            continue

        player_gaps = []
        player_confirmed = 0
        for key in weights:
            metric = getattr(player.stats, key, None)
            if not metric or not metric.is_usable():
                player_gaps.append(key)
                missing_total += 1
            else:
                player_confirmed += 1
                confirmed_total += 1

        if player_gaps:
            gaps.append(
                {
                    "player": player.name,
                    "club": player.club,
                    "league": player.league,
                    "league_source": player.league_source,
                    "league_note": player.league_note,
                    "pos": player.pos,
                    "role": player.role,
                    "confirmed": player_confirmed,
                    "missing": len(player_gaps),
                    "missing_metrics": player_gaps,
                    "priority": "HIGH" if player.pos in ("FW", "CM") and player.role == "starter" else "MEDIUM",
                }
            )

    total = confirmed_total + missing_total
    return {
        "team": team_name,
        "total_metrics": total,
        "confirmed": confirmed_total,
        "missing": missing_total,
        "coverage_pct": round(confirmed_total / total * 100, 1) if total else 0,
        "gaps": sorted(gaps, key=lambda x: (x["priority"] == "HIGH", x["missing"]), reverse=True),
    }


if __name__ == "__main__":
    print("WC 2026 Scoring Engine loaded")
    print(f"League quality multipliers: {len(LEAGUE_QUALITY)}")
    print(f"Attacker metrics: {len(ATTACKER_WEIGHTS)}")
    print(f"Midfielder metrics: {len(MIDFIELDER_WEIGHTS)}")
    print(f"Defender metrics: {len(DEFENDER_WEIGHTS)}")
    print(f"GK metrics: {len(GK_WEIGHTS)}")
