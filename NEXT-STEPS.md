# Next steps for Fran

What's left that only you can do (accounts, decisions), as of
27 December 2026. Start with "Before 1 January".

| # | What | Where | Time | Status |
|---|---|---|---|---|
| 0 | Stop the old server code | Server, or your host's website | 2 min | **Before 1 January** |
| 1 | Set Neon's limits, deploy, clean the listings | Neon, then the server | 45 min, mostly waiting | **To do.** Cuts the Neon bill, fixes wrong rankings |
| 2 | AdSense: wait, then reapply | AdSense dashboard | 5 min, from mid-January | Waiting (rejected 8 Dec) |
| 3 | Search Console and Bing | Google / Bing webmaster sites | 15 min | To do |
| 4 | Build traffic and publish | Anywhere | Ongoing | To do |
| 5 | Decisions for Claude | Reply in a session | 2 min | See the open boxes |

---

## Before 1 January: stop the old code

Neon's $5 limit resets on 1 January. The code on the server now would
use it up again in about a day: in December it cost over $100. Stop it
first, in one of two ways:

- [ ] From a laptop:

      cd /opt/agenttape
      docker compose -f infra/cloud/docker-compose.cloud.yml stop

- [ ] Or from a phone: log in to the company that hosts the server and
      switch the server off.

The site keeps showing its last saved pages while the server is off.
While you're in there, note what the server costs a month. Nobody has
checked this yet, and it counts towards the £10.

---

## 1. Deploy the server, then clean the listings

**Why it matters:** `juice`, a small repo, is the #2 agent. It was credited
with 5.6 million weekly downloads of an unrelated npm package called
"juice", and with every Bluesky post containing the word. Bluesky data
started on 21 Dec, so the movers list has filled up with other
ordinary-word names (assay, Maestro, SAGE, Trading). Do this before any
Hacker News post.

- [ ] In the Neon console, set the compute size to 0.25 CU for both the
      minimum and the maximum, check that scale to zero is on, and set the
      spending limit to $8. Do this before starting the server. Why:
      `infra/cloud/README.md`, "Updates and cost".
- [ ] Create a key at https://openrouter.ai/keys (no credit needed) and add
      `OPENROUTER_API_KEY=...` to `/opt/agenttape/.env`. Without it both
      traffic signals skip, and old traffic readings stop counting after
      14 days.
- [ ] Deploy the branch to the server first:

      ssh deploy@5.189.139.144
      cd /opt/agenttape
      git fetch origin
      git checkout ccr-59df72da-f2y4os && git pull
      docker compose -f infra/cloud/docker-compose.cloud.yml up -d --build --remove-orphans

- [ ] Wait until `curl -s https://api.agenttape.com/status` shows an
      `updated_at` time. The first copy of the site takes a few minutes.
- [ ] Then tell Claude to merge `ccr-59df72da-f2y4os` into `main`. The
      website rebuilds on merge and needs a working server, or it could
      replace good pages with empty ones. Afterwards, on the server:
      `git checkout main && git pull`.
- [ ] The next day, look at the compute use in Neon. It should be about
      1.7 CU-hours a day ($0.18). Over 3 means something is wrong: tell
      Claude.
- [ ] Preview the clean-up. It writes nothing:

      docker compose -f infra/cloud/docker-compose.cloud.yml exec discovery python -m scripts.clean_listings

- [ ] Read the list. If a package really does belong to its agent, add it to
      `apps/discovery/scripts/seed_package_names.json` and the script will
      leave it alone.
- [ ] Run it again with `--apply`. It **permanently deletes** the download
      readings of wrongly matched packages, and takes duplicate listings
      out of the rankings (their pages keep working).
- [ ] Add the closed-source agents. The first line previews, the second writes:

      docker compose -f infra/cloud/docker-compose.cloud.yml exec discovery python -m scripts.seed_closed_source
      docker compose -f infra/cloud/docker-compose.cloud.yml exec discovery python -m scripts.seed_closed_source --apply

- [ ] Preview the check for listings that aren't agents (model files,
      courses, reading lists, skill packs, deleted projects). It writes
      nothing and takes a few minutes:

          docker compose -f infra/cloud/docker-compose.cloud.yml exec discovery python -m scripts.audit_listings

- [ ] Read the list. If something should stay, add it under `list` in
      `apps/discovery/src/discovery/known_projects.json`, push and rebuild
      discovery. Then run it again with `--apply`. It takes them out of the
      rankings, and their pages keep working.
- [ ] The next day, see what's still missing or unclear. This reads Redis
      only, so it doesn't add to the Neon bill. Paste the output to Claude to
      settle it, now and about once a month:

          docker compose -f infra/cloud/docker-compose.cloud.yml exec discovery python -m discovery.review

- [ ] Check https://agenttape.com about an hour later. `juice` should have
      dropped. GitHub Copilot and Devin should have pages. Traffic is
      collected once a day, so it can take a day to show.

**What changes in the scores:** on 23 Dec readings the same 20 models stay
in the top 20, and most models move by less than a point. o3 and Perplexity
Sonar fall by about 7.

**What changes in how it runs:** every score is recalculated every 15
minutes in the day (UTC) and hourly overnight, and visitors read a saved
copy instead of querying the database. If the month's spending runs ahead
of $6, updates slow down by themselves.

### Previous deploy, 20 Dec

`21f93e8` was deployed to the Contabo server (`5.189.139.144`) on
20 Dec. Migrations 0014 and 0015 ran, the data fills ran, and the new
scoring is live:

- **Community scores:** 98 of the top 100 models have one (none before).
- **Artificial Analysis is saving again:** 812 models fetched, 227
  matched. The key works (it uses AA's free-tier endpoint).
- **Efficiency:** Claude Opus 5.5 is at 88 (it was 43).
- **Top of /models:** Claude Opus 5.5, Claude Sonnet 5.5, Gemini 4 Argon,
  Muse Spark 1.3, Claude Fable 5.1.
- One leaderboard feed, MMLU-Pro, returned 0 rows (see Known gaps).

### Deploying next time

```bash
ssh deploy@5.189.139.144
cd /opt/agenttape
git pull
docker compose -f infra/cloud/docker-compose.cloud.yml up -d --build
# `migrate` runs alembic upgrade head before the services start.
```

The build takes about 25 minutes, mostly the discovery image. If you
change `/opt/agenttape/.env` while a build is running, run
`docker compose -f infra/cloud/docker-compose.cloud.yml up -d --force-recreate --no-deps <service>`
afterwards: compose reads `.env` when the build starts, not when it ends.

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

- [x] **Bluesky:** done 20 Dec. The old password in `.env` wasn't an app
      password, so every login failed and the account got rate-limited
      until about 04:00 UTC on 21 Dec. A new app password is in `.env`;
      Bluesky data starts once the limit lifts.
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

- [ ] **Check and post the abandoned-agents finding.** The article is live from
      `apps/web/content/articles/half-of-new-ai-agents-stop.mdx`, with its
      data in `apps/web/public/data/`. Read it
      through first and change anything you would say differently. Open a few of the
      "stopped" repos in the CSV on GitHub: the figures come from
      AgentTape's own readings and weren't checked against GitHub.
      Suggested Hacker News title: **Half the AI agents we found in October
      have already stopped**. Post the article link as a normal submission
      (not Show HN), and be around to answer comments for a few hours.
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

- [ ] **Vercel plan:** if the site is on the free Hobby plan, its terms
      allow non-commercial use only. Showing ads needs Pro, at $20 a month,
      which is over the £5 to £10 budget by itself. Decide before
      reapplying to AdSense.
- [x] **Remove the mypy / OpenTelemetry article.** Done 20 Dec: moved
      off the site to `docs/articles/`.
- [x] **Hide jailbreak-tool pages from Google.** Done 20 Dec: AI
      jailbreak tools and "abliterated" models are noindexed and out of
      the sitemap (`isSafetyBypassTool` in `apps/web/lib/indexable.ts`).
      iPhone/iOS jailbreak tools stay indexed.
- [ ] **Re-index hidden pages that earn search clicks**: needs the list
      from section 3.
- [x] **Send the Models, Trending, New and Sectors tables in the page
      HTML.** Done 22 Dec.
- [ ] **Publish the ratings and usage article.** Held in
      `docs/articles/top-rated-vs-most-used-ai-models.mdx`, off the site. Its
      traffic figures need redoing from OpenRouter's official feed first,
      which needs the API key. To publish: move it to
      `apps/web/content/articles/` and its CSV to `apps/web/public/data/`.
- [x] **Add API traffic to agent scores.** Built 23 Dec, not deployed.
      Traffic can raise a score and can't lower one. App names are matched
      through `apps/ingestion/src/ingestion/sources/openrouter_apps.json`;
      `python -m discovery.review` shows busy apps missing from it.
- [x] **List closed-source agents.** Built 23 Dec, not deployed: 13 products
      in `apps/discovery/scripts/seed_closed_source.json`. What can't be
      measured about them counts as typical.
- [x] **Add well-known open agents that discovery missed.** Built 27 Dec,
      not deployed. OpenHands, OpenClaw, Kilo Code, Goose, Aider, Strix, Grok
      Build and about 65 others are on a hand-checked list
      (`apps/discovery/src/discovery/known_projects.json`) that is looked up
      by name every day. How projects are found and judged was rebuilt:
      see "Finding agents" in `docs/architecture.md`. The first days will
      add roughly 1,500 to 2,000 listings, the most popular first.
- [ ] **Shorter or curated agent pages:** index only the top few hundred
      agents, or add a short "Fran's take" to the top ones for you to
      write.

---

## Known gaps (later work, no action needed now)

- **Benchmarks:** 119 of 296 current text models had none on 9 Dec. The
  Artificial Analysis feed is saving again since 20 Dec, which should cut
  this a lot.
- **News and Google Trends for ordinary-word names** (orca, caveman) can
  still match unrelated results. Bluesky was fixed on 22 Dec; these weren't.
- **MMLU-Pro leaderboard feed** fetched 0 rows on 20 Dec; its source
  has probably moved.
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
