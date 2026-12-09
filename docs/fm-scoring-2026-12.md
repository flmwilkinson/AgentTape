# Foundation-model scoring and the model board, December 2026

Four problems with how foundation models were ranked, and what changed.

1. **Price outweighed capability.** Efficiency (price and speed) had 20% of
   the weight against Quality's 35%. A cheap mid-tier model could cancel
   most of a frontier model's Quality lead, so the top 10 was mostly
   "Flash" models, with Claude Opus 5.5 (Quality 99) at #7.
2. **Community had no data.** The pillar read GitHub contributors and
   Hugging Face likes. Models are admitted from OpenRouter with neither
   linked, so every model was Unrated on 10% of its score.
3. **New flagships read as unmeasured.** Quality needed three benchmarks.
   A model with one (often LMArena, which lists new models first) was
   Unrated on Quality, so Gemini 4 Carbon, #1 on LMArena, ranked #253.
4. **The board listed models several times.** 685 rows: 303 current text
   models, 17 image or audio models, and 365 rows that were billing tiers
   (`:batch`, `:free`, `:tee`), dated snapshots, `-latest` aliases or
   models OpenRouter no longer serves.

## What changed

### Weights (`apps/scoring/src/scoring/config.py`)

| Pillar     | Before | After |
|------------|-------:|------:|
| Quality    | 0.35   | 0.45  |
| Adoption   | 0.25   | 0.20  |
| Community  | 0.10   | 0.15  |
| Efficiency | 0.20   | 0.10  |
| Momentum   | 0.10   | 0.10  |

### Efficiency is capped at Quality (`compute.cap_efficiency`)

Superseded the same day by value against the price–quality frontier (see
"Value-based pricing" below). The cap is still used for models with no
benchmarks, and in fixed-anchor mode.

Being cheap and fast counts only as far as the model is good. Qwen2.5 7B
(Quality 52, Efficiency 96) now reads Efficiency 52. With no Quality on
file, the cap is the fill the headline uses for a missing Quality.

### Partial Quality below three benchmarks (`compute.benchmark_quality`)

Each missing benchmark counts as the 50th percentile, so one result at the
top of LMArena gives (100 + 50 + 50) / 3 ≈ 67. The case the three-benchmark
floor was added for (Gemini 3 Flash Preview at 98.1 from one LMArena row,
above Claude Opus 4.7) would read 65, below any model proven on three.
The rule is shared with applications, the few of which have benchmarks.

### Community data (`apps/ingestion/src/ingestion/sources/fm_community.py`)

Two daily ingestors, both public with no API key:

- `lmarena_votes`: blind head-to-head votes on LMArena, "overall"
  category, summed over a model's reasoning-effort entries ("Claude Opus
  5.5" + "Claude Opus 5.5 (High)"). Matched strictly (the arena name must
  be our slug or its tail) so a dated snapshot's votes don't land on the
  undated model. Covers closed models. 173 models matched on 9 Dec.
- `hf_model_hub`: for open-weight models, the Hugging Face repo from
  OpenRouter's `hugging_face_id`, then likes, 30-day downloads and the
  number of fine-tunes, adapters, quantizations and merges built on it
  (`hf_derivative_models`). 168 models on 9 Dec. Downloads also feed the
  Adoption "downloads" group, which was empty for every model.

Community is two equal groups, voters and builders. A closed model has no
Hub repo, so its votes carry the pillar. 286 of 685 models are rated,
against none before.

Migration `0014_fm_community` adds the two signal sources.

### Fixed along the way (`fm_leaderboards.py`)

- The LMArena rating was read from every category (coding, creative
  writing, ...: ~11,000 rows, cut off at 5,000) and a model kept whichever
  category came last. Gemini 4 Carbon was stored at 1518 against its
  overall 1539. It now reads the overall category only.
- When several leaderboard rows matched one model, the last one won. Now
  the best exact match wins, so "Claude Opus 5.5 (High)" counts rather than
  the lower plain entry, and a fine-tune's row can't stand in for its base
  model.

### The board (`apps/web/lib/models.ts`, `components/models-board.tsx`)

- One ranking per output: Text (296), Image (7), Audio & video (6).
- Variant rows are folded into the main model and listed on it ("also
  batch tier, free tier"). Models OpenRouter no longer serves are hidden.
  "Show variants & retired" brings back all 369.
- Rank is the position on that tab's list. The API's `rank_now` counts
  every row, so the first ten read #1, #3, #4, #5, #8.
- Open weights and reasoning come from OpenRouter's catalogue
  (`is_open_weight`, `supported_parameters`) instead of guessing from the
  maker or the name.
- The catalogue is read by the web server (cached an hour) because 349
  models lost their stored OpenRouter facts to an old retention bug. They
  are matched by their homepage URL, which is their OpenRouter page.

## Effect on the text board

Simulated on live data from 9 Dec: today's pillar values, the new
weights, the efficiency cap, partial Quality (benchmark percentiles
recomputed from `/agents/{slug}/benchmarks`, matching the live Quality to
within 0.4 on average) and the Community readings above. Adoption is held
at today's values, so the new downloads group isn't included. "Rank today"
is the position on the tidied text board.

| # | Today | Score | After the change | Score | Quality | Efficiency | Community | Rank today |
|---|---|---|---|---|---|---|---|---|
| 1 | GLM 5.3 Flash | 63.4 | Claude Sonnet 5.5 | 73.9 | 94 | 54 | 61 | 2 |
| 2 | Claude Sonnet 5.5 | 63.0 | Claude Opus 5.5 | 72.3 | 99 | 43 | 62 | 7 |
| 3 | DeepSeek V4 Flash | 62.1 | GLM 5.3 Flash | 72.0 | 82 | 74 | 69 | 1 |
| 4 | DeepSeek V4.1 Flash | 62.0 | GPT-5.6 Luna | 70.6 | 83 | 72 | 66 | 5 |
| 5 | GPT-5.6 Luna | 61.7 | GLM 5.3 | 70.5 | 86 | 70 | 65 | 6 |
| 6 | GLM 5.3 | 61.5 | DeepSeek V4.1 Flash | 70.2 | 83 | 81 | 68 | 4 |
| 7 | Claude Opus 5.5 | 59.9 | Qwen3.8 27B | 70.0 | 76 | 64 | 79 | 8 |
| 8 | Qwen3.8 27B | 59.5 | Claude Fable 5.1 | 69.6 | 97 | 29 | 63 | 28 |
| 9 | MiMo-V2.6-Pro | 58.5 | Gemini 3.8 Flash | 69.4 | 90 | 64 | 70 | 12 |
| 10 | Claude Haiku 5.5 | 58.5 | Muse Spark 1.3 | 69.0 | 91 | 61 | 65 | 13 |
| 11 | Mistral Large 4 | 58.4 | Claude Opus 5 | 68.8 | 92 | 36 | 72 | 32 |
| 12 | Gemini 3.8 Flash | 58.1 | Muse Wonder | 67.7 | 91 | 45 | 61 | 26 |
| 13 | Muse Spark 1.3 | 58.1 | GPT-6.1 Sol | 67.5 | 89 | 50 | 61 | 20 |
| 14 | MiniMax M3 | 57.9 | Gemini 3.7 Flash | 67.3 | 89 | 67 | 65 | 16 |
| 15 | Gemini 3.6 Flash | 57.3 | MiMo-V2.6-Pro | 66.8 | 92 | 66 | 49 | 9 |
| 16 | Gemini 3.7 Flash | 57.1 | Gemini 4 Argon | 66.8 | 94 | 42 | 64 | 39 |
| 17 | GPT-6.1 Terra | 56.9 | Muse Spark 1.2 | 66.4 | 83 | 63 | 62 | 19 |
| 18 | MiniMax M3.1 Flash | 56.8 | Gemini 3.6 Flash | 66.3 | 79 | 67 | 65 | 15 |
| 19 | Muse Spark 1.2 | 56.7 | GPT-5.6 Sol | 66.3 | 82 | 34 | 67 | 38 |
| 20 | GPT-6.1 Sol | 56.3 | Claude Haiku 5.5 | 66.3 | 85 | 81 | 61 | 10 |

Newest flagships, today → after: Gemini 4 Carbon #253 → #67, Claude
Fable 5.2 #274 → #103, Gemini 4 Neon #250 → #76. They stay below models
with full data because one benchmark earns partial credit only. Their
LMArena ratings will also be re-read under the category fix.

## Value-based pricing (Efficiency, second change)

How the people who price and compare LLMs think about value, and what we
took from each:

- **Cost per task, not per token.** Artificial Analysis publishes what it
  costs to run each model through one Intelligence Index task, reasoning
  tokens included
  ([methodology](https://artificialanalysis.ai/methodology/intelligence-benchmarking)).
  A model that is cheap per token but thinks for ten times as long costs
  more per answer, so per-token rankings and per-task rankings often
  disagree. The research version is cost-of-pass, the expected cost of
  one correct answer ([arXiv 2504.13359](https://arxiv.org/abs/2504.13359)).
- **Value is relative to the frontier.** Cost-of-pass compares each model
  with the cheapest model that achieves the same result. OpenRouter's
  advice is the same in practice: set the quality bar, then take the
  cheapest model that clears it by more than the run-to-run noise.
- **Fixed price anchors go stale.** The price of a given capability level
  falls by 9x to 900x a year depending on the level
  ([Epoch AI](https://epoch.ai/data-insights/llm-inference-price-trends)).
  Our "$5/M scores 50" anchor would mark every model as cheap within a
  year.
- **Blend prices the way agents spend.** Artificial Analysis now blends
  7 parts cached input, 2 parts input, 1 part output (it used 3 input : 1
  output before). Agents resend a long, mostly cached prompt every turn.
  Our blend was the plain mean of input and output, which weighted output
  about five times too heavily and ignored caching.

### What changed

- **Artificial Analysis ingestor rebuilt** (`sources/artificial_analysis.py`).
  AA retired `/api/v2/data/llms/models` on 4 Nov 2026 and it returns
  410 Gone, so **no AA benchmarks or speeds had landed since then**. This
  is most of why 119 current text models have no benchmarks. The ingestor
  now reads `/api/v2/language/models` (falling back to `/free` for a
  free-tier key), pages through it, reads both the old and new evaluation
  names, takes speed from `performance_v3`, and matches creators by name,
  since the new API has no creator slug. It also stores cost per task as
  a new signal, `aa_cost_per_task` (migration 0015).
- **Per-token blend is 7:2:1** (`sources/openrouter_pricing.py`). A model
  with no cache price pays its input price for the cached parts. Claude
  Opus 5.5 goes from $12/M to $2.94/M, and Qwen3.6 Plus (no cache price)
  from $1.14/M to $0.49/M.
- **Efficiency is value against the frontier** (`compute.ValueFrontier`,
  setting `EFFICIENCY_VALUE_FRONTIER`, on by default):

  ```
  P*    = cheapest price among models with Quality >= Q - 2
  value = clamp(100 + 50 * log10(P* / P), 0, 100)
  Efficiency = 0.7 * value + 0.3 * speed
  ```

  On the frontier scores 100, 10x the cheapest equally good option 50,
  100x 0. Price is cost per task where AA has it, else the per-token
  blend, each compared within its own population. Only admitted models
  with three or more benchmarks and a price define the frontier, so one
  lucky benchmark can't mark everyone down. A model with no benchmarks
  is placed at the Quality fill and capped there, as before. No price
  means Efficiency is Unrated. The frontier is built once per recompute
  batch in one query.
- **Board** (`lib/models.ts`, `components/models-board.tsx`): a `$/M`
  column (the same 7:2:1 blend, sortable cheapest first), a "best value"
  label on models no equal-or-better model undercuts, and a "Best value"
  filter.
- **Methodology page** explains the formula and links the sources.

### Effect

The live snapshot has no cost per task (there is no Artificial Analysis
key in the development environment), so this is per-token only. On the 9 Dec data the text
frontier is 9 models: Claude Opus 5.5 ($2.94), Claude Sonnet 5.5 ($1.47),
MiMo-V2.6-Pro ($0.18), Claude Haiku 5.5 ($0.077), GLM 5.3 Flash ($0.069),
MiniMax M3.1 Flash, DeepSeek V4 Flash, Ling 3.0 Flash VL and Ling 3.0
Flash.

| # | With the cap | Score | With value | Score | Quality | Eff (cap) | Eff (value) | Rank with cap |
|---|---|---|---|---|---|---|---|---|
| 1 | Claude Sonnet 5.5 | 73.9 | Claude Sonnet 5.5 | 77.3 | 94 | 54 | 89 | 1 |
| 2 | Claude Opus 5.5 | 72.3 | Claude Opus 5.5 | 76.7 | 99 | 43 | 87 | 2 |
| 3 | GLM 5.3 Flash | 72.0 | Claude Fable 5.1 | 74.0 | 98 | 29 | 73 | 8 |
| 4 | GPT-5.6 Luna | 70.7 | GLM 5.3 Flash | 71.7 | 82 | 74 | 70 | 3 |
| 5 | GLM 5.3 | 70.6 | Gemini 3.8 Flash | 70.0 | 90 | 64 | 69 | 9 |
| 6 | DeepSeek V4.1 Flash | 70.2 | DeepSeek V4.1 Flash | 69.6 | 83 | 81 | 74 | 6 |
| 7 | Qwen3.8 27B | 70.0 | Muse Spark 1.3 | 69.5 | 91 | 61 | 65 | 10 |
| 8 | Claude Fable 5.1 | 69.7 | GPT-5.6 Luna | 69.3 | 83 | 72 | 58 | 4 |
| 9 | Gemini 3.8 Flash | 69.4 | Claude Opus 5 | 69.1 | 92 | 36 | 38 | 11 |
| 10 | Muse Spark 1.3 | 69.0 | GLM 5.3 | 69.1 | 86 | 70 | 54 | 5 |
| 11 | Claude Opus 5 | 68.9 | Qwen3.8 27B | 68.6 | 76 | 64 | 49 | 7 |
| 12 | Muse Wonder | 67.7 | MiMo-V2.6-Pro | 68.6 | 92 | 66 | 84 | 15 |
| 13 | GPT-6.1 Sol | 67.4 | Gemini 3.7 Flash | 68.1 | 89 | 67 | 74 | 14 |
| 14 | Gemini 3.7 Flash | 67.4 | GPT-6.1 Sol | 67.8 | 89 | 50 | 54 | 13 |
| 15 | MiMo-V2.6-Pro | 66.8 | Muse Wonder | 67.8 | 91 | 45 | 46 | 12 |
| 16 | Gemini 4 Argon | 66.8 | Gemini 4 Argon | 66.9 | 94 | 42 | 44 | 16 |
| 17 | Muse Spark 1.2 | 66.5 | Grok 4.6 | 66.3 | 88 | 54 | 55 | 21 |
| 18 | Gemini 3.6 Flash | 66.4 | DeepSeek V4 Flash | 66.2 | 72 | 72 | 85 | 31 |
| 19 | Claude Haiku 5.5 | 66.3 | Claude Haiku 5.5 | 65.6 | 85 | 81 | 74 | 19 |
| 20 | GPT-5.6 Sol | 66.3 | GPT-6 Luna | 65.2 | 81 | 77 | 71 | 25 |

Speeds were backed out of today's Efficiency, so treat the last digit as
approximate. 17 of the top 20 are the same models; the mean move across
the text board is 14 places, mostly in the long tail. The best models are
no longer marked down for costing more than weak ones (Opus 5.5
Efficiency 43 → 87), while a model priced far above an equally good one
is (GPT-5.6 Sol at $4.79/M against DeepSeek V4.1 Flash at $0.025/M for
the same Quality: 34 → 16).

## What is still weak

- **Benchmark coverage.** 119 of the 296 current text models have no
  benchmark at all, so Quality, now 45% of the score, is a fill for them.
  This is the biggest remaining gap. Artificial Analysis and llm-stats are
  wired but don't cover them.
- **LMArena votes favour older models.** Votes accumulate over a model's
  life, so GPT-4 Turbo has more than Claude Opus 5.5. On the log scale the
  gap is about 15 Community points (about 2 headline points).
- **Retired models still have scores and pages.** The board hides them;
  the scorer, the FM-50 index and the sitemap don't know yet.
- **The new AA client is tested on recorded responses only.** There is
  no Artificial Analysis key in the development environment. Check the
  first run's log line, `artificial_analysis: N models from <endpoint>`.
  If nothing was fetched, check the key at artificialanalysis.ai. Cost
  per task needs it.
- **Quality is general.** The frontier uses one Quality number. A model
  that is poor value overall can be the best value for coding. Per-task
  frontiers (coding, agentic) would need Quality per category first.
- **Image and audio models** are priced per token like text models, which
  says little about what an image costs.

## Rolling back

Each part is a setting on the scoring service. Set in the environment and
restart, then recompute:

- `WEIGHT_FM_ADOPTION=0.25 WEIGHT_FM_QUALITY=0.35 WEIGHT_FM_EFFICIENCY=0.20 WEIGHT_FM_COMMUNITY=0.10`
- `EFFICIENCY_VALUE_FRONTIER=false` (fixed $/M anchor plus speed, capped
  at Quality; the anchor is now $1.50/M to suit the 7:2:1 blend)
- `EFFICIENCY_CAPPED_BY_QUALITY=false` (with the line above: no cap)
- `QUALITY_PARTIAL_COVERAGE=false`
- `VALUE_QUALITY_TOLERANCE` (default 2) and `EFFICIENCY_VALUE_WEIGHT`
  (default 0.7) tune the frontier.

The Community ingestors can be left running; with the old weights
Community counts 10%.

## Deploying

Web changes deploy with the push to `main`. The scoring, ingestion and
migration changes need the server (they include scoring v2, which isn't
deployed yet either):

```
ssh deploy@<server-ip>
cd /opt/agenttape
git pull
docker compose -f infra/cloud/docker-compose.cloud.yml up -d --build
# Community readings: run the two new ingestors once instead of waiting a day
docker compose -f infra/cloud/docker-compose.cloud.yml exec ingestion python -m ingestion.run lmarena_votes
docker compose -f infra/cloud/docker-compose.cloud.yml exec ingestion python -m ingestion.run hf_model_hub
docker compose -f infra/cloud/docker-compose.cloud.yml exec ingestion python -m ingestion.run fm_leaderboards
# Value pricing: re-read prices on the 7:2:1 blend and pull AA again
docker compose -f infra/cloud/docker-compose.cloud.yml exec ingestion python -m ingestion.run openrouter_price_blended
docker compose -f infra/cloud/docker-compose.cloud.yml exec ingestion python -m ingestion.run artificial_analysis
docker compose -f infra/cloud/docker-compose.cloud.yml exec scoring python -m scoring.run recompute
```

`up` runs migrations 0014 and 0015 before the services start.
