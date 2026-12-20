# Next steps for Fran

What's left that only you can do (server, accounts, decisions), as of
20 December 2026. Work top to bottom: section 1 matters most.

| # | What | Where | Time | Status |
|---|---|---|---|---|
| 1 | Deploy the server | Hetzner, over SSH | ~20 min | **Not done.** The live site still runs the old scoring |
| 2 | AdSense: wait, then reapply | AdSense dashboard | 5 min, from mid-January | Waiting (rejected 8 Dec) |
| 3 | Search Console and Bing | Google / Bing webmaster sites | 15 min | To do |
| 4 | Build traffic and publish | Anywhere | Ongoing | To do |
| 5 | Decisions for Claude | Reply in a session | 2 min | Waiting on you |

---

## 1. Deploy the server (do this first)

Three finished changes are on `main` but not running. On 20 Dec the live
API still showed no Community score for any model, and the old Efficiency
formula:

- **Scoring v2** (6 Dec): a pillar with no data counts at 0.75 of the
  median instead of zero.
- **Capability first** (`72ab9f7`, 9 Dec): Quality 45% / Efficiency 10%,
  partial credit for new models, Community data from LMArena and Hugging
  Face.
- **Value pricing** (`a7e747d`, 9 Dec): Efficiency compares price with the
  cheapest equally good model. This change also fixes the Artificial
  Analysis feed, which has saved **nothing since 4 Nov**: AA retired its
  old API. That gap is most of why many new models show no benchmarks.

The website half of all three is already live on Vercel. The methodology
page describes the new formulas, so the site is ahead of its own scores
until you deploy.

### Before you start: the Artificial Analysis key

The ingestor reads `ARTIFICIAL_ANALYSIS_API_KEY` from `/opt/agenttape/.env`.

- [ ] SSH in and check the line is there: `grep -c ARTIFICIAL_ANALYSIS_API_KEY /opt/agenttape/.env`
      (prints `1` if it is; this doesn't show the key).
- [ ] Log in at [artificialanalysis.ai](https://artificialanalysis.ai) and
      check your key is still active. Get a new one if it isn't, and put
      it in `.env` as `ARTIFICIAL_ANALYSIS_API_KEY=...`.

Without the key, everything else still works; you just won't get AA
benchmarks, speeds or cost per task.

### Deploy

```bash
ssh deploy@<your-hetzner-ip>
cd /opt/agenttape
git pull
docker compose -f infra/cloud/docker-compose.cloud.yml up -d --build
# `up` runs the database migrations (0014, 0015) before the services start.

# Fill the new data now instead of waiting for the 03:30 UTC daily run:
C="docker compose -f infra/cloud/docker-compose.cloud.yml"
$C exec ingestion python -m ingestion.run lmarena_votes
$C exec ingestion python -m ingestion.run hf_model_hub
$C exec ingestion python -m ingestion.run fm_leaderboards
$C exec ingestion python -m ingestion.run openrouter_price_blended
$C exec ingestion python -m ingestion.run artificial_analysis
$C exec scoring python -m scoring.run recompute
```

### Check it worked

- [ ] The `artificial_analysis` run logs a line like
      `artificial_analysis: <N> models from https://artificialanalysis.ai/api/v2/language/models`
      (or `.../free`), with N in the hundreds. If it says `no ARTIFICIAL_ANALYSIS_API_KEY` or
      returned 401/403, see the key step above.
- [ ] Models now have Community scores (about 280 of them):

  ```bash
  curl -s "https://api.agenttape.com/agents?entity_kind=foundation_model&sort=score&limit=5" \
    | python3 -c "import json,sys; [print(a['name'], a['score']['agent_score'], 'community', a['score']['community']) for a in json.load(sys.stdin)['items']]"
  ```

- [ ] The top of agenttape.com/models looks roughly like the simulation:
      Claude Sonnet 5.5, Claude Opus 5.5, Claude Fable 5.1, GLM 5.3 Flash,
      Gemini 3.8 Flash. New AA data will move it a little.
- [ ] Claude Opus 5.5's Efficiency is about 87 (it was 43).

### If something looks wrong

Each scoring change can be switched off without a code change. Add the
line to `/opt/agenttape/.env`, run the `up -d` line again, then
`scoring.run recompute`:

| To undo | Add to `.env` |
|---|---|
| Value pricing (back to a fixed price anchor) | `EFFICIENCY_VALUE_FRONTIER=false` |
| Partial credit for new models | `QUALITY_PARTIAL_COVERAGE=false` |
| New weights | `WEIGHT_FM_ADOPTION=0.25 WEIGHT_FM_QUALITY=0.35 WEIGHT_FM_EFFICIENCY=0.20 WEIGHT_FM_COMMUNITY=0.10` (one per line) |

To roll back the code itself, see `docs/deploy.md`. The details of
every change are in `docs/fm-scoring-2026-12.md` and
`docs/scoring-v2-comparison.md`.

### While you're on the server

- [ ] **Bluesky:** no model has Bluesky data. Check `.env` has
      `BLUESKY_HANDLE` and `BLUESKY_APP_PASSWORD`. Use an app password
      from [bsky.app/settings/app-passwords](https://bsky.app/settings/app-passwords),
      not your login.
- [ ] **Reddit (optional):** the Reddit signals are off without
      `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET` and `REDDIT_USER_AGENT`.
      Register a "script" app at
      [reddit.com/prefs/apps](https://www.reddit.com/prefs/apps).
- [ ] **Uptime check (optional, free):** add one
      [UptimeRobot](https://uptimerobot.com) HTTP check on
      `https://api.agenttape.com/healthz` so you hear if the API goes
      down.

---

## 2. AdSense

Google rejected the site on 8 Dec for "Low value content". `ads.txt`
reads **Authorized**, so the setup itself is fine. The content fixes are
live. Google's wording asks for "a consistent presence on the web" and
"user interest", which take time (sections 3 and 4).

- [ ] **Don't reapply before about mid-January 2027** (4 to 6 weeks after
      8 Dec). Reapplying quickly with little visible change is the most
      common cause of a second rejection.
- [ ] In **Auto ads** settings, turn **anchor ads** off or move them to
      the top. On phones they sit next to the site's bottom navigation
      bar, which invites accidental taps.
- [ ] When you reapply: click **"I confirm I have fixed the issues"**,
      then **Request review**, and leave it running. If you're rejected
      again, paste the email into a session.
- Never click your own ads or ask anyone to, and never buy traffic.
  These are the usual reasons accounts get banned.

---

## 3. Search engines

- [ ] **Google Search Console:** resubmit `https://agenttape.com/sitemap.xml`.
- [ ] **Search Console → Performance → Pages, last 3 months:** note any
      `/agents/...` pages that get clicks. Some of these may now be
      hidden from Google. Send the list to Claude and they can be put
      back in the index.
- [ ] **[Bing Webmaster Tools](https://www.bing.com/webmasters):** add the
      site and submit the sitemap. It's free and takes about 10 minutes.
      Bing's index also feeds other search tools, and the site isn't
      there yet.

---

## 4. Build traffic and publish

This is what Google means by "user interest" and "consistent presence".

- [ ] **Publish about one article a week** for the next month or two,
      on AI agents and models, written or properly edited by you.
      Claude can draft from the live data, but don't publish drafts
      unedited.
- [ ] **Badge outreach:** every agent page has a "Ranked on AgentTape"
      badge. Tell the makers of the top 50 to 100 agents and models their
      rank and that the badge exists. A badge in a GitHub README links
      back to the site.
- [ ] **Post data-led pieces** (weekly movers, the model usage article)
      on X, LinkedIn, Bluesky, r/LocalLLaMA and r/AI_Agents (check each
      subreddit's self-promotion rules). Try a Show HN when there's
      something new.
- [ ] **Directories:** There's An AI For That, Futurepedia, AlternativeTo,
      and the GitHub "awesome AI agents" lists.
- [ ] **Measure humans, not bots:** about 41% of Vercel page views come
      from Singapore, which is likely crawlers. Filter Singapore out in
      Vercel Analytics, or judge by Search Console clicks.

---

## 5. Decisions waiting on you

Reply "yes" or "no" to any of these in a session and Claude will do it.

- [ ] **Remove the mypy / OpenTelemetry article** ("Fixing mypy's 'Call
      to untyped function LoggingInstrumentor'"), or move it to the GitHub
      repo. It's about this project's own code, off the site's topic,
      which Google's guidance warns against.
- [ ] **Hide jailbreak-tool pages from Google** (e.g. `/agents/ai-jailbreak`),
      as was done for adult-themed agents. Google's publisher policies are
      wary of content about getting around safety protections.
- [ ] **Re-index hidden pages that earn search clicks**: needs the list
      from section 3.
- [ ] **Send the Models, Trending, New and Sectors tables in the page
      HTML.** Today they're built in the browser, so a crawler that
      doesn't run JavaScript sees about 60 words. Bigger job; it lowers an
      AdSense risk.
- [ ] **Shorter or curated agent pages:** index only the top few hundred
      agents, or add a short "Fran's take" to the top ones for you to
      write.

---

## Known gaps (later work, no action needed now)

- **Benchmarks:** 119 of 296 current text models had none on 9 Dec. The
  Artificial Analysis fix in section 1 should cut this a lot.
- **Social "talk" signals** (Hacker News, Bluesky, GitHub mentions, news)
  are mostly zero. The GitHub mentions query looks broken.
- **LMArena votes favour older models**, because votes pile up over a
  model's life (about 2 headline points).
- **Retired models** are hidden on the board but still scored, in FM-50
  and in the sitemap.
- **One Quality number:** a model can be poor value overall but the best
  value for coding. Image and audio models are priced per token, which
  says little about what an image costs.

## Working locally

- First time: `make install` at the repo root (needs `pnpm`, `uv`, Docker
  and `make`), then `make dev` for Postgres, Redis and the Python
  services. See `README.md`.
- Website against the live data:
  `cd apps/web && NEXT_PUBLIC_API_URL=https://api.agenttape.com pnpm dev`.
- Tests: `uv run pytest` in `apps/api`, `apps/ingestion` or
  `apps/scoring`. The database tests start Postgres in Docker, so Docker
  must be running.
- Server setup from scratch and day-to-day commands (logs, forcing the
  daily run): `infra/cloud/README.md`.
