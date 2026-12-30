# Next steps for Fran

What's left that only you can do (accounts, decisions), as of
30 December 2026. Start at section 1: the database settings need to be
changed **before 1 January**.

| # | What | Where | Time | Status |
|---|---|---|---|---|
| 1 | Database settings, then deploy the server | Neon, Vercel, server | 10 min from you | **To do before 1 Jan** |
| 2 | AdSense: wait, then reapply | AdSense dashboard | 5 min, from mid-January | Waiting (rejected 8 Dec) |
| 3 | Search Console and Bing | Google / Bing webmaster sites | 15 min | To do |
| 4 | Build traffic and publish | Anywhere | Ongoing | To do |
| 5 | Decisions for Claude | Reply in a session | 2 min | 3 of 5 done; 2 waiting on you |

---

## 1. Bring the database back, cheaply

**What happened:** the database (Neon) cost about $128 in December,
because the old code kept it awake all day. Your spending limit then
switched it off on 27 December. It comes back on 1 January.

**What changed:** the new code collects data all the time but opens the
database once an hour, for a few minutes. It keeps its own running
estimate of the bill, and slows down or stops before $14 a month.

### You, before 1 January

- [ ] **Neon: cap the size.** Project AgentTape → Branches → your main
      branch → Computes → Edit. Set the **maximum** (and minimum) to
      **0.25 CU**. This matters most: until the new code is deployed, the
      old code will start spending again on 1 January, and this cap keeps
      that to about 65 cents a day.
- [ ] **Neon: raise the spending limit** from $5 to **$15** a month.
- [ ] **Vercel:** Project → Settings → Environment Variables. Add
      `REVALIDATE_SECRET` with a long random password you make up. Keep it
      for the next step, and don't paste it into a chat.
- [ ] **Server:** add these lines to `/opt/agenttape/.env`, with the same
      password on the second line:

      SITE_REVALIDATE_URL=https://agenttape.com/api/revalidate
      SITE_REVALIDATE_SECRET=<the same password>
      NEON_MONTHLY_BUDGET_USD=14
      NEON_COMPUTE_UNITS=0.25

The Vercel and server steps only make new data show up sooner. Without
them, pages refresh every 30 minutes instead.

### Claude, once the database is back

- [ ] Deploy the server from the `hourly-window` branch. It can't be done
      while the database is off.
- [ ] Check the first hourly window and the budget estimate.
- [ ] Only then merge the pull request into `main`. **Don't merge it
      sooner:** merging rebuilds the website, and while the API has no data
      that would replace the good pages people see now with empty ones.
- [ ] Preview the listings clean-up, which writes nothing, and show you
      the list:

      docker compose -f infra/cloud/docker-compose.cloud.yml exec discovery python -m scripts.clean_listings

- [ ] After your OK, run it with `--apply`. It **permanently deletes** the
      download readings of wrongly matched packages, and takes duplicate
      listings out of the rankings (their pages keep working). This is
      what fixes `juice`, a small repo ranked #2 because it was credited
      with 5.6 million downloads of an unrelated package. Do it before any
      Hacker News post.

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

How the hourly window works, and how to check on it:
`infra/cloud/README.md`, "The hourly database window".

### If something looks wrong

Each scoring change can be switched off without a code change. Add the
line to `/opt/agenttape/.env` and run the `up -d` line again. The next
hourly window picks it up:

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
