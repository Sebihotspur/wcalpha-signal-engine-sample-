# WCALPHA — signal engine sample

Four excerpted files from WCALPHA, a forecasting system for the 2026 World Cup
that priced every team's championship odds against Polymarket in real time,
using signals extracted from official FIFA match reports on top of a
pre-tournament Monte Carlo simulation.

I'm not a software engineer by background — I designed this (what to model,
how to validate it, when to trust or override it) and built it by directing
Claude (Anthropic's AI) as a coding collaborator through the full pipeline.
The code below is what that collaboration produced; the design decisions
behind it — why the calibration ledger can't backtest already-played matches,
why two signal types are deliberately left unscored, why the scoring engine
attaches a confidence tier to every input — were mine.

This is not the full private repo — it's a hand-picked sample of the parts of
the pipeline that are most representative of the actual thinking: the
player-scoring math, the recursive bracket simulation, and the validation
methodology that checked whether any of it actually worked. No proprietary
data, market positions, or third-party information is included.

**Full write-up:** the case study covering the system end to end, the real
trading track record, and the honest limitations, is here:
`https://claude.ai/code/artifact/df51b65e-fca7-4f08-908f-b88d6270a6e0`

## What's here

| File | What it does |
|---|---|
| `scripts/alpha_scoring_engine.py` | Scores every player in the tournament field against their positional peer population — z-scored per metric, weighted by league quality, position, role, and minutes played, with a confidence tier (`CONFIRMED` / `CALCULATED` / `ESTIMATED`) attached to every input value so a thin data sample can't quietly pass as a strong signal. |
| `scripts/build_chained_alpha.py` | The "Full Path" championship probability: a recursive walk of the live knockout bracket that resolves, round by round, who's actually likely to be playing whom — rather than trusting placeholder team names in future rounds — and combines that with the alpha-adjusted pairwise win probability at every step. |
| `scripts/build_alpha_calibration_ledger.py` | The validation layer. Freezes a prediction the moment a real match is set, never revises it, and grades it once the result is known — a forward-looking-only design specifically to avoid the model quietly grading its own homework. This is what eventually produced the tournament's real, closed-out verdict on whether the signal layer beat the base model (see the case study). |
| `web/alphaProb.ts` | The TypeScript mirror of the same probability formula, used directly in the live site so every page shows one consistent number instead of two disagreeing ones. |
| `config/league_quality_v3.json` | The league-strength multiplier table the scoring engine reads — included so `alpha_scoring_engine.py` isn't referencing a file you can't see. |

## Why these four

Between them they show the three things I think matter most in a system like
this: turning noisy real-world data into a defensible number (the scoring
engine), composing that number correctly across a branching, uncertain
structure (the chained bracket resolver), and being honest about whether any
of it is actually working (the calibration ledger). The TypeScript file is
included because keeping one formula correct across two languages, by hand,
is a real maintenance cost — not because it's the most interesting code here.

## Notes on running this

These files are excerpted from a larger pipeline and read from data files
(`wcalpha-web/web_data/*.json`, `output/live/*.json`) that aren't included —
they're here to be read, not run standalone. `alpha_scoring_engine.py` is the
exception: it's a pure calculation module with no network calls and no
external data dependency beyond the included config file.
