# Scoring v2: old and new rankings compared

This compares AgentScore before and after the three changes proposed in
`docs/methodology-review-2026-12.md`, as built on the session branch
(`ccr-4f4b72a0-kveqtj`):

1. **Missing pillars.** A pillar with no data counts at 0.75 × the
   median of that pillar for the agent's kind, instead of zero.
   Coverage (the share of weight on measured pillars) is recorded with
   each score.
2. **Grouped installs.** An application's installs from PyPI, npm,
   crates.io, Docker and Hugging Face are one group, scored as the best
   channel plus 10% of each other one. A zero MCP-registry reading counts
   as no data.
3. **Re-weighted Adoption.** Adoption is a weighted mean of signal
   groups. Foundation models: tokens 0.40, repos 0.25, Hugging Face
   downloads 0.15, talk 0.20 (Hacker News, Bluesky, GitHub mentions,
   news and stars averaged). Applications: installs 0.45, stars 0.20,
   talk 0.25, MCP listing 0.10.

Nothing here is live. Merging needs your go-ahead and a redeploy of the
scoring service (see "Shipping it" at the end).

## Method

Data is from the public API on 6 December 2026: all 3,613 scored agents
(680 foundation models, 2,933 applications), their current pillar
scores, and the latest reading of every Adoption signal.

The old scores are reproduced exactly from that data: 3,613 of 3,613
headlines, and 3,607 of 3,613 Adoption values. The other six are
applications with an active star-spike flag, whose stars the scorer
excludes (natsu0529-agent-mcts: (34.3 + 0 + 0 + 0) / 4 = 8.57, the
stored value).

The new scores use the scoring package's own functions
(`combine_groups`, `combine_pillars`). Quality, Momentum, Community and
Efficiency are unchanged by v2, so the stored values are used. The
pillar medians come from the same population:

| Kind | Adoption | Quality | Momentum | Community | Efficiency |
|---|---:|---:|---:|---:|---:|
| Foundation model | 35.4 | 55.3 | 50.0 | none rated | 74.4 |
| Application | 15.2 | 50.0 | 50.1 | 17.8 | n/a |

No foundation model has a Community rating, so for models that pillar
still counts as zero (see data problem 4).

## Summary

- **Scores track usage more closely.** Across the 429 models with
  OpenRouter traffic, the rank correlation between AgentScore and 30-day
  tokens rises from 0.40 to 0.51. For Adoption alone it rises from 0.67
  to 0.82.
- **The top of each board barely moves.** 23 of the new top 25 models
  were in the old top 25. FM-50 swaps one model (Gemini 3.5
  Flash in, Mistral Large out). TAPE-100 swaps 12 applications.
- **Heavily used models with data gaps rise.** The free listings of
  Nemotron 3 Ultra (12.2T tokens) and ERNIE 5.5 Flash Preview (7.2T) move
  from about 470th to about 240th. Amazon Ergo moves from 224th to 184th.
  No model with traffic now scores below 15; 36 did before.
- **Claude Fable 5.2's score rises, its rank doesn't.** It goes from 16.2
  to 36.2, which clears the noindex bar, but from 433rd to 450th. Its
  Efficiency is measured at 10.2, while a model with no Efficiency
  reading is credited 0.75 × 74.4 = 55.8. Only matching more benchmarks
  will fix Fable 5.2 (review problem 6).
- **Well-known applications missing a Quality rating enter TAPE-100.**
  Langflow (157k stars) moves from 228th to 76th and OpenBB from 223rd
  to 92nd. Under the old rule a missing Quality pillar cost them 20 points
  of ceiling, and their Adoption was diluted by zero readings.
- **Scores rise overall.** The median model goes from 24.4 to 41.4 and
  the median application from 21.7 to 25.5. The noindex thresholds were
  set on the old scale, so they move in the same change (see below).
- **Data problems matter more than the formula.** Four Adoption signals
  are zero or missing for nearly every agent, and 170 agents get no
  GitHub data at all because of a `.git` suffix. These are listed at the
  end.

## Choosing the missing-pillar factor

Each row is a different rule for an unmeasured pillar, all with the v2
Adoption. "Sparse" means coverage of 35% or less (the free tiers, for
example, have Adoption and Momentum and nothing else).

| Rule | Score vs tokens (ρ) | Median model | Models with coverage < 60% in FM-50 | Apps with coverage < 60% in TAPE-100 | Fable 5.2 | Amazon Ergo | Nemotron 3 Ultra (free) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Old formula, missing = 0 | 0.40 | 24.4 | 0 | 0 | 433 | 224 | 471 |
| v2 Adoption, missing = 0 | 0.43 | 27.7 | 0 | 0 | 401 | 237 | 419 |
| Missing = 0.5 × median | 0.48 | 36.6 | 0 | 0 | 426 | 211 | 342 |
| **Missing = 0.75 × median** | **0.51** | **41.3** | **0** | **0** | **450** | **184** | **250** |
| Missing = 25th percentile | 0.51 | 39.5 | 0 | 0 | 471 | 204 | 273 |
| Missing = 1.0 × median | 0.52 | 46.3 | 7 | 0 | 516 | 154 | 111 |
| Shrink toward median (k = 0.3) | 0.47 | 47.8 | 13 | 6 | 426 | 146 | 246 |

0.75 × median gets nearly all of the correlation gain without letting a
thinly measured model into an index. At 1.0 × median, seven models with
coverage under 60% reach FM-50. The shrinkage formula proposed in the
review does worse on both counts, so the branch uses 0.75. With that
factor no low-coverage agent reaches FM-50 or TAPE-100, so a separate
coverage gate on indexes isn't needed yet. Add one (coverage ≥ 0.6) if
the factor is ever raised.

## Foundation models: new top 25

| New | Old | Model | Old score | New score | Adoption old → new | Coverage | Tokens (30d) |
|---:|---:|---|---:|---:|---|---:|---:|
| 1 | 1 | Anthropic: Claude Haiku 5.5 | 63.7 | 69.4 | 39.1 → 61.7 | 90% | 2.2T |
| 2 | 2 | DeepSeek: DeepSeek V4 Flash | 63.6 | 67.6 | 46.9 → 62.7 | 90% | 1.5T |
| 3 | 6 | Z.ai: GLM 5.3 | 62.7 | 67.3 | 46.6 → 64.8 | 90% | 3.8T |
| 4 | 7 | DeepSeek: DeepSeek V4.1 Flash | 62.1 | 67.3 | 45.7 → 66.1 | 90% | 16.5T |
| 5 | 4 | DeepSeek: DeepSeek V4.1 Flash 1017 | 62.8 | 66.9 | 46.9 → 63.2 | 90% | 55.0T |
| 6 | 5 | Meta: Muse Spark 1.3 | 62.8 | 66.8 | 36.4 → 52.5 | 90% | 109B |
| 7 | 3 | Z.ai: GLM 5.3 Flash | 62.8 | 66.2 | 52.3 → 65.8 | 90% | 12.7T |
| 8 | 8 | OpenAI: GPT-5.6 Luna | 61.1 | 65.5 | 40.0 → 57.7 | 90% | 828B |
| 9 | 9 | OpenAI: GPT-6 Luna | 59.2 | 64.8 | 39.9 → 62.4 | 90% | 4.6T |
| 10 | 13 | Anthropic: Claude Opus 5.5 | 57.8 | 63.5 | 44.0 → 66.7 | 90% | 14.2T |
| 11 | 14 | Meta: Muse Wonder | 57.6 | 63.2 | 26.9 → 49.6 | 90% | 136B |
| 12 | 11 | Xiaomi: MiMo-V2.6-Pro | 58.4 | 63.2 | 32.0 → 51.2 | 90% | 1.8T |
| 13 | 15 | Google: Gemini 3.8 Flash | 57.2 | 63.1 | 37.3 → 61.0 | 90% | 1.0T |
| 14 | 12 | Anthropic: Claude Sonnet 5.5 | 58.3 | 63.0 | 42.4 → 61.3 | 90% | 4.4T |
| 15 | 16 | Google: Gemini 3.7 Flash | 57.0 | 61.7 | 34.4 → 53.0 | 90% | 229B |
| 16 | 10 | Mistral: Mistral Large 4 | 58.6 | 61.3 | 40.2 → 50.9 | 90% | 229B |
| 17 | 18 | MiniMax: MiniMax M3.1 Flash | 56.1 | 61.1 | 33.9 → 54.0 | 90% | 5.6T |
| 18 | 20 | OpenAI: GPT-6 Sol | 55.8 | 61.0 | 33.2 → 54.2 | 90% | 236B |
| 19 | 24 | OpenAI: GPT-6.1 Terra | 55.3 | 61.0 | 32.1 → 55.1 | 90% | 973B |
| 20 | 17 | Anthropic: Claude Opus 5 | 56.7 | 61.0 | 41.7 → 58.9 | 90% | 182B |
| 21 | 27 | Anthropic: Claude Fable 5.1 | 54.9 | 60.2 | 33.1 → 54.1 | 90% | 210B |
| 22 | 26 | StepFun: Step 5 Preview | 55.2 | 60.1 | 33.0 → 52.9 | 90% | 5.8T |
| 23 | 21 | DeepSeek: DeepSeek V4 Pro | 55.8 | 59.9 | 43.0 → 59.7 | 90% | 775B |
| 24 | 22 | SpaceXAI: Grok 4.6 | 55.5 | 59.9 | 31.8 → 49.4 | 90% | 69B |
| 25 | 19 | Z.ai: GLM 4.7 | 55.8 | 59.8 | 37.1 → 52.8 | 90% | 45B |

Every model here is rated on every pillar except Community (which no
model has), so the changes at the top come from Adoption. Models with more traffic gain more: Opus
5.5 (14.2T tokens) moves up three places, Mistral Large 4 (229B) down six.

## The 20 most-used models

| Tokens (30d) | Model | Old score (rank) | New score (rank) | Coverage |
|---:|---|---:|---:|---:|
| 55.0T | DeepSeek: DeepSeek V4.1 Flash 1017 | 62.8 (#4) | 66.9 (#5) | 90% |
| 16.5T | DeepSeek: DeepSeek V4.1 Flash | 62.1 (#7) | 67.3 (#4) | 90% |
| 14.2T | Anthropic: Claude Opus 5.5 | 57.8 (#13) | 63.5 (#10) | 90% |
| 12.7T | Z.ai: GLM 5.3 Flash | 62.8 (#3) | 66.2 (#7) | 90% |
| 12.2T | NVIDIA: Nemotron 3 Ultra (free) | 12.6 (#471) | 45.1 (#250) | 35% |
| 9.4T | NVIDIA: Nemotron 3.5 Super VL (free) | 11.9 (#492) | 44.3 (#278) | 35% |
| 7.2T | Baidu: ERNIE-5.5-Flash-Preview (free) | 13.5 (#461) | 45.9 (#230) | 35% |
| 5.8T | StepFun: Step 5 Preview | 55.2 (#26) | 60.1 (#22) | 90% |
| 5.6T | MiniMax: MiniMax M3.1 Flash | 56.1 (#18) | 61.1 (#17) | 90% |
| 4.6T | OpenAI: GPT-6 Luna | 59.2 (#9) | 64.8 (#9) | 90% |
| 4.4T | Anthropic: Claude Sonnet 5.5 | 58.3 (#12) | 63.0 (#14) | 90% |
| 4.0T | Tencent: Hy4 flash | 32.4 (#194) | 51.0 (#124) | 55% |
| 3.8T | Z.ai: GLM 5.3 | 62.7 (#6) | 67.3 (#3) | 90% |
| 3.7T | OpenAI: GPT-6.1 Sol | 52.3 (#46) | 58.5 (#35) | 90% |
| 2.4T | MoonshotAI: Kimi K3.1 Pro | 53.0 (#43) | 57.8 (#40) | 90% |
| 2.3T | DeepSeek: DeepSeek V4 Flash 0731 | 32.5 (#193) | 51.9 (#105) | 55% |
| 2.2T | Anthropic: Claude Haiku 5.5 | 63.7 (#1) | 69.4 (#1) | 90% |
| 2.2T | Anthropic: Claude Fable 5.2 | 16.2 (#433) | 36.2 (#450) | 55% |
| 1.8T | MiniMax: MiniMax M3 | 53.8 (#33) | 58.8 (#31) | 90% |
| 1.8T | Xiaomi: MiMo-V2.6-Pro | 58.4 (#11) | 63.2 (#12) | 90% |

The free tiers still sit mid-table at 35% coverage, with no Quality and
no Efficiency reading. That's the intended effect: well above where
missing data put them, and below every fully rated model with more than
1T tokens. Three fully rated models with over 100B tokens do rank below
them: Gemini 2.5 Flash-Lite, Claude Sonnet 4.6 and Claude Opus 4.6. The
free tiers' pages stay noindexed where a main model page exists.

The biggest fallers are old models with almost no traffic, which stay
put while better-used models pass them: o1 (8M tokens) goes from 255th
to 603rd, GPT-4 (9M) from 384th to 670th.

## Applications: new top 25

| New | Old | Application | Old score | New score | Adoption old → new | Coverage |
|---:|---:|---|---:|---:|---|---:|
| 1 | 3 | pi | 55.7 | 72.7 | 42.5 → 85.0 | 100% |
| 2 | 1 | crewai | 58.6 | 70.1 | 34.9 → 63.6 | 100% |
| 3 | 2 | open-webui | 57.9 | 67.1 | 22.3 → 45.1 | 100% |
| 4 | 13 | langfuse/langfuse | 51.5 | 64.2 | 35.3 → 67.0 | 100% |
| 5 | 6 | hermes-agent | 54.0 | 62.6 | 25.2 → 46.7 | 100% |
| 6 | 10 | graphify | 52.1 | 62.5 | 33.3 → 59.1 | 100% |
| 7 | 4 | open-design | 54.4 | 62.3 | 27.5 → 47.3 | 100% |
| 8 | 5 | ECC | 54.2 | 61.6 | 38.5 → 57.0 | 100% |
| 9 | 8 | ollama | 53.0 | 61.2 | 29.4 → 50.1 | 100% |
| 10 | 18 | OmniRoute | 50.7 | 60.9 | 32.4 → 58.1 | 100% |
| 11 | 96 | affaan-m/everything-claude-code | 43.2 | 60.7 | 32.1 → 57.0 | 80% |
| 12 | 34 | open-code-review | 49.1 | 60.6 | 33.7 → 62.3 | 100% |
| 13 | 14 | ruflo | 51.1 | 60.3 | 30.6 → 53.8 | 100% |
| 14 | 12 | gemini-cli | 51.8 | 60.3 | 27.0 → 48.1 | 100% |
| 15 | 11 | caveman | 52.0 | 60.0 | 29.0 → 48.9 | 100% |
| 16 | 7 | daily_stock_analysis | 53.1 | 59.4 | 20.3 → 36.2 | 100% |
| 17 | 16 | Flowise | 50.9 | 58.8 | 27.9 → 47.9 | 100% |
| 18 | 15 | garak | 50.9 | 58.7 | 25.3 → 44.8 | 100% |
| 19 | 19 | claude-code | 50.6 | 58.7 | 30.3 → 50.6 | 100% |
| 20 | 17 | cline | 50.9 | 58.3 | 32.3 → 50.9 | 100% |
| 21 | 28 | deepseek-harness | 49.5 | 58.2 | 25.4 → 47.2 | 100% |
| 22 | 21 | Agent-Reach | 50.1 | 58.1 | 27.0 → 46.9 | 100% |
| 23 | 24 | paperclip | 49.8 | 57.6 | 28.7 → 48.2 | 100% |
| 24 | 35 | opencode | 49.0 | 57.6 | 19.9 → 41.6 | 100% |
| 25 | 27 | Codewhale | 49.6 | 57.4 | 27.4 → 47.1 | 100% |

The median application's Adoption goes from 8.2 to 15.2. Most of that
comes from the MCP rule. The MCP-registry reading is 0 for all 2,933
applications, and the old mean counted it, so an application with one
other Adoption signal lost half its Adoption. pi's only other signal is
125,826 stars, so its Adoption goes from (85.0 + 0) / 2 to 85.0.

That points at a weakness the branch doesn't fix: 72 of the new
TAPE-100 have no install signal, so their Adoption rests on stars plus
a talk group that is mostly zeros. Stars carrying Adoption is review
problem 8, and it was just as true before (73 of the old TAPE-100).

### TAPE-100 changes

| Entering | Old → new rank | Old → new score | Coverage |
|---|---:|---:|---:|
| career-ops | 145 → 35 | 40.5 → 56.1 | 80% |
| GoogleChrome/modern-web-guidance | 111 → 50 | 42.4 → 54.3 | 100% |
| everything-claude-code | 170 → 57 | 39.3 → 53.9 | 80% |
| orca | 149 → 60 | 40.4 → 53.4 | 80% |
| gepa-ai/gepa | 116 → 61 | 42.3 → 53.4 | 100% |
| mu | 107 → 73 | 42.6 → 52.0 | 100% |
| langflow | 228 → 76 | 35.8 → 51.7 | 80% |
| impeccable | 212 → 87 | 36.4 → 50.5 | 80% |
| ChatTTS | 101 → 88 | 43.1 → 50.4 | 100% |
| AReaL | 200 → 89 | 37.0 → 50.2 | 80% |
| OpenBB | 223 → 92 | 35.9 → 49.7 | 80% |
| Understand-Anything | 234 → 98 | 35.6 → 49.6 | 80% |

| Leaving | Old → new rank | Old → new score | Coverage |
|---|---:|---:|---:|
| Front-End-Checklist | 64 → 110 | 45.8 → 48.9 | 100% |
| hindsight | 73 → 120 | 44.9 → 48.2 | 100% |
| cli | 77 → 128 | 44.6 → 47.9 | 100% |
| mobilerun | 80 → 101 | 44.3 → 49.5 | 100% |
| Mika | 81 → 102 | 44.2 → 49.5 | 100% |
| clipy | 85 → 119 | 44.0 → 48.3 | 100% |
| ai-memory | 87 → 103 | 43.9 → 49.3 | 100% |
| E2B | 91 → 152 | 43.7 → 46.8 | 100% |
| eve | 92 → 157 | 43.6 → 46.4 | 100% |
| Awesome-AITools | 95 → 121 | 43.3 → 48.2 | 100% |
| mirage | 98 → 115 | 43.2 → 48.6 | 100% |
| OpenCLI | 99 → 105 | 43.1 → 49.0 | 100% |

Eight of the twelve entrants were missing only Quality. The leavers are
fully rated and score a little higher than before, but less than the
entrants gain. E2B is the one leaver that looks wrong. Its Adoption only
goes from 23.2 to 31.0 because its talk group is all zeros (see data
problem 3).

Lower down, the biggest risers are npm packages with large install
counts and no GitHub data. Desktop Commander (1.0M weekly npm installs)
moves from 2,315th to 251st, and Vercel's detect-agent from 2,658th to
503rd. Both have a `.git` suffix on their repository (data problem 2), so
they still have no stars, Community or Quality.

## The review's stars-plus-PyPI example

The review's example, an application with 5,000 stars that also
publishes a PyPI package with 200 monthly downloads, still loses
Adoption under v2 (61.6 → 38.9, against 45.2 before). That's deliberate.
Installs are better evidence of use than stars, so a weak install
number pulls the estimate down. What the branch fixes is a second,
smaller registry lowering the score: an npm package with 20,000 weekly
installs that adds a small PyPI wrapper now gains a little. The review
promised more than its own proposal delivered; the methodology page on
the branch describes what the code does.

## Data problems found along the way

These are outside the three changes but limit what any formula can do.

1. **The MCP registry signal is zero for all 2,933 applications,
   including the 475 tagged as MCP servers.** The official registry now
   wraps each entry in a `server` object and pages with
   `metadata.nextCursor`. `apps/ingestion/src/ingestion/sources/mcp.py`
   reads `name` and `repository` from the top level and looks for
   `next_cursor`, so it matches nothing and reads one page. Glama, the
   other source, now returns 401 without an API key, and its licence
   requires visible attribution and a link to the Glama listing on any
   page that shows its data. About a third of registry names take the
   form `io.github.<owner>/<server>`, so matching should use that as
   well as repository URLs. I tried that against 1,500 pages of the
   registry (150,000 entries, still not the end): 43 applications match,
   only 23 of the 475 tagged as MCP servers. Fixing the parser is cheap,
   but the official registry alone won't make this a strong signal.
   Under v2 a missing listing costs nothing, so the broken signal no
   longer pulls anyone down.
2. **170 agents have a `.git` suffix on their GitHub repository**
   (`wonderwhy-er/desktopcommandermcp.git`, for example), 165 of them
   discovered through npm. None of them has a stars, contributors or
   issues reading. Stripping the suffix at discovery, plus a one-off
   update of the existing rows, would give them GitHub data.
3. **Three talk signals are nearly always zero, and one has no data.**
   GitHub mentions is non-zero for 1 of 677 models and 29 of 2,885
   applications (maximum 2). Stack Overflow questions is non-zero for 3 of
   2,924 applications. Bluesky has no readings at all. News has readings
   for 47 models and 181 applications. The GitHub mentions ingestor sends
   `pushed:>date` to the code search API, which as far as I know only
   supports that qualifier for repository search. That would explain
   the zeros, but I couldn't confirm it from here. These zeros make up
   most of the talk group (0.25 of application Adoption, 0.20 for
   models). I tested dropping GitHub mentions and Stack Overflow
   instead: 33 of TAPE-100 changed, 81 applications lost every Adoption
   reading (47 of them became Unrated), and stars carried Adoption alone
   for most of the rest. Fixing
   the ingestors is the better route.
4. **No foundation model has a Community rating.** No model has a
   contributors or Hugging Face likes reading on file, so the 0.10 weight
   does nothing and model coverage tops out at 90%. Either collect them
   (Hugging Face likes are public) or move the weight elsewhere.
5. **37 repositories are listed more than once** (88 agents in all), so
   some projects hold two TAPE-100 places. Five such pairs are in the new
   TAPE-100 and four were in the old one, including claude-code /
   anthropics-claude-code and everything-claude-code /
   affaan-m-everything-claude-code (the same project also appears a
   third time as ECC, after a repository rename).

## Shipping it

The branch holds:

- `apps/scoring`: the formula, the settings `missing_pillar_factor`
  (0.75) and `population_stats_ttl_seconds` (3600), and tests. All 36
  scoring tests pass, including the database tests against a local
  Postgres 16, along with ruff and strict mypy.
- `apps/web`: methodology, about page and FAQ wording, the pillar-bar
  note, and new noindex thresholds.

**Noindex thresholds.** With the old bars (25 for applications, 15 for
models), indexed pages would go from 965 to 1,532 applications and from
414 to 537 models. The branch raises them to 29 and 30. That keeps
applications at about the same count (997, of which 169 are new to the
index and 137 drop out). Models go to 511: 101 join, mostly free
listings with no main model page, and 4 drop out. A bar of 36 would
keep models near today's count (419), but it would drop o1, GPT-4o and
GPT-4 Turbo, which people still search for.

**Order of operations.** Vercel deploys the web app as soon as main
changes, but the scoring service only changes when it's redeployed on
the server. Until then the new thresholds would apply to old scores and
noindex models scoring 15 to 30. So merge and redeploy together:

1. Merge the branch to main.
2. On the server (`ssh deploy@<server-ip>`, then `cd /opt/agenttape`):
   `git pull`, then
   `docker compose -f infra/cloud/docker-compose.cloud.yml up -d --build`.
3. The scoring service recomputes every agent 20 seconds after it
   starts. Pillar medians come from stored scores, so that first pass
   fills gaps using old Adoption medians. Run
   `docker compose -f infra/cloud/docker-compose.cloud.yml exec scoring python -m scoring.run recompute`
   a few minutes later to settle it, or wait for the next hourly pass.
4. FM-50 and TAPE-100 pick up the changes at the Monday 03:00 UTC
   rebalance.

**Rollback.** Setting `MISSING_PILLAR_FACTOR=0` in `/opt/agenttape/.env`
and running
`docker compose -f infra/cloud/docker-compose.cloud.yml up -d --force-recreate scoring`
restores the old headline rule. The Adoption grouping has no switch; reverting the commit undoes it.
