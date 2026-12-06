# Methodology review, December 2026

A review of how AgentScore is calculated (`apps/scoring/src/scoring/compute.py`)
against what the public page (`apps/web/app/methodology/page.tsx`) says, with
proposed changes ranked by how much they would improve the scores' usefulness.

Data points below come from the live API on 5 December 2026 (680 foundation
models, 371 with OpenRouter traffic).

## Already corrected on the page

These were statements that didn't match the code. Fixing them changed no score.

- Docker pulls are an all-time count, not 30 days.
- Blended price is the mean of input and output prices, and free listings
  have no price reading.
- The score ceiling is the sum of the rated pillars' weights. A foundation
  model without a Quality rating can't pass 65; the page said a 3-pillar
  model "caps at 80".
- The pillar lists are a hand-kept copy of `PILLAR_SOURCES`, not rendered
  from it.
- Mean percentile is only head-to-head consistent when two models share the
  same benchmarks.
- TAPE-100 is application-only; the page said it covered both kinds.

## What already works

- Every point traces to a stored signal reading, and agent pages show them.
- Absolute anchors keep a score stable when other agents join or leave.
- Quality uses percentile ranks, with a three-benchmark floor.
- Manipulation flags exclude the affected signal and expire after 14 days.
- Changes ship as commits with a public changelog.

## Problems, most important first

### 1. The headline mixes quality with how much data we have

A missing pillar counts as zero. That makes the headline partly a measure of
data coverage, and readers can't tell a weak model from an unmeasured one.

- Claude Fable 5.2, released 9 November, is the 18th most-used model (2.1T
  tokens in 30 days) and ranks 432nd of 680 with a score of 16.2. It has one
  benchmark on file (lmarena), so Quality is Unrated and the most it can score
  is 65.
- Amazon Ergo, the strongest launch of the month, ranks 225th (30.1).
- Three of the seven most-used models (free listings of Nemotron 3 Ultra,
  Nemotron 3.5 Super VL and ERNIE 5.5 Flash Preview) score 11.8 to 13.6. That's
  below the noindex threshold for model pages (15).
- Across the 371 models with traffic, AgentScore and usage have a rank
  correlation of 0.44.

**Proposal.** Score over the rated pillars only, shrunk toward the median
for that kind in proportion to missing weight:

    score = (Σ wᵢ·pᵢ + k·median) / (Σ wᵢ + k)        with k ≈ 0.3

Publish coverage (the sum of rated weights, e.g. "65% coverage") beside every
score. Use coverage, not a depressed score, to gate index membership and
indexing (e.g. coverage ≥ 0.6).

### 2. Adding a signal can lower a pillar

A pillar is the plain mean of whichever signals have readings. An application
with 5,000 GitHub stars has Adoption 61.6. If it also publishes a PyPI package
with 200 monthly downloads, Adoption drops to 45.2. Shipping to more registries
is penalised, and the same happens to open models with small Hugging Face
numbers.

**Proposal.** Add installs across PyPI, npm, crates.io and Docker into one
"installs" figure before scaling, or score each channel and take the maximum
plus a small breadth bonus. Give each remaining signal a fixed weight within
its pillar so a missing one drops out cleanly.

### 3. Chatter outweighs usage in foundation-model Adoption

FM Adoption averages eight signals equally. Two measure use (OpenRouter
tokens, GitHub repos), four measure talk (Hacker News, Bluesky, GitHub
mentions, tech news), and two only exist for open-weight models (stars,
Hugging Face downloads).

The talk signals also saturate early. Hacker News and Bluesky reach 100 at 120
mentions a week and news at 960 a month, while tokens would need 10¹⁶ (the
busiest model, at 54.8T, scores 85.9). Any flagship maxes out the talk half
whatever its usage.

**Proposal.** Weight Adoption by what it claims to measure: tokens 0.40,
repos 0.25, downloads 0.15, talk 0.20 combined. Or move the talk signals into
Momentum or a separate Attention measure.

### 4. Anchors are hand-picked and static

The anchors set where each signal scores 50. The code comments show them being
retuned case by case (the token anchor moved from 1B to 100M). No anchor is
tied to the population.

**Proposal.** Recalculate anchors each quarter as the median non-zero reading
per kind, publish the table on the methodology page, and stamp a methodology
version on every stored score so history charts can mark the change.

### 5. Momentum is noisy at small counts and slow on rolling sums

- 1 → 2 Hacker News mentions scores 100, the same as 100 → 200.
- A signal first seen in the last 7 days gets 60 for nothing.
- Token momentum is the 7-day change in a 30-day rolling sum, so launches show
  up late and falls are muted.

**Proposal.** Use a smoothed log ratio, e.g.
`50 + 25·log₂((now + k) / (then + k))` with k at a tenth of the anchor; compute
token momentum from 7-day sums (the daily chart data is already fetched); and
score a new signal as 50.

### 6. Quality depends on who else was tested

Each benchmark's percentile is computed against whichever models happen to have
a result on it.

- The Open LLM Leaderboard, which Hugging Face retired in 2025, only covers open
  models. A mid-size open model can sit in its 90th percentile, and that counts
  as much as a frontier benchmark.
- A benchmark with five entrants gives percentiles in steps of 25, at the same
  weight as one with 300.
- Results never expire.
- New flagships wait weeks for three matches. Fable 5.2 still has only lmarena
  after 26 days, which suggests name matching against Artificial Analysis
  misses new releases.

**Proposal.** Weight each benchmark by log(entrants) and recency; drop
benchmarks with no new results in six months; consider pairwise ratings on
shared benchmarks (Bradley–Terry); and alert when a model with more than 1T
tokens has fewer than three benchmarks.

### 7. Application "Quality" measures maintenance, not capability

Most applications have no benchmark, so their Quality is issue close rate plus
first-response time. The pillar's question reads "How capable is this on the
work that matters?". Rename it Maintenance (or Health) for applications, or
split it.

### 8. GitHub stars still count as adoption

AgentTape's own article on stars argues they're a weak, gameable signal, yet
stars sit in application Adoption and Momentum and in FM Adoption with the same
weight as installs. Move stars to Community at reduced weight.

### 9. Efficiency uses a 1:1 price blend

Real workloads are input-heavy, and Artificial Analysis blends 3:1. Under the
current mean, Claude Opus 5.5's price scores 28.4; under 3:1 it would score 38.7.
Free listings get Efficiency from speed alone. Quality per dollar would also be
a more useful buyer signal than price on its own.

### 10. Cross-kind comparability is inconsistent

The `compute.py` docstring says scores are "directly comparable across kinds";
the page says they aren't. Indexes now keep the kinds apart. Any list that
mixes them (search results, for example) should show a percentile within kind.

## Making the scores more useful to readers

- Show coverage next to each score, and a one-line "why this score" built from
  the top contributing signals and the missing pillars.
- For models, show rank within price tier, since a $4 model and a $0.15 model
  rarely compete for the same work.
- Publish the anchor table on the page (it currently points to the source).
- Mark methodology changes on score history charts.
