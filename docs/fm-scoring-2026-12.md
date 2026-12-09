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

## Rolling back

Each part is a setting on the scoring service. Set in the environment and
restart, then recompute:

- `WEIGHT_FM_ADOPTION=0.25 WEIGHT_FM_QUALITY=0.35 WEIGHT_FM_EFFICIENCY=0.20 WEIGHT_FM_COMMUNITY=0.10`
- `EFFICIENCY_CAPPED_BY_QUALITY=false`
- `QUALITY_PARTIAL_COVERAGE=false`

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
docker compose -f infra/cloud/docker-compose.cloud.yml exec scoring python -m scoring.run recompute
```

`up` runs migration 0014 before the services start.
