# Next steps for Fran

What's left that only you can do (accounts, decisions), as of
1 January 2027. The database is back and the new version is live; nothing
here is urgent.

| # | What | Where | Time | Status |
|---|---|---|---|---|
| 1 | Keep an eye on the database bill | Neon | 1 min a week in January | Live since 1 Jan |
| 2 | AdSense: wait, then reapply | AdSense dashboard | 5 min, from mid-January | Waiting (rejected 8 Dec) |
| 3 | Search Console and Bing | Google / Bing webmaster sites | 15 min | To do |
| 4 | Build traffic and publish | Anywhere | Ongoing | To do |
| 5 | Decisions for Claude | Reply in a session | 2 min | 3 waiting on you |

---

## 1. The database, and what runs by itself

**What happened:** the database (Neon) cost about $128 in December,
because the old code kept it awake all day, and your spending limit
switched it off on 27 December. Since 1 January the new code collects
data all the time but opens the database once an hour, for a few minutes.

**What limits the bill now:** Neon is capped at its smallest size
(0.25 CU) with a $15 spending limit. Our own estimate slows updates down,
then stops them, before $14 a month.

- [ ] **Once a week in January:** look at Neon → Billing. It should be
      heading for well under $10 for the month.
- [ ] **Optional:** new data shows on the site up to 30 minutes late. To
      make it immediate, add `REVALIDATE_SECRET` in Vercel (Settings →
      Environment Variables) with a long random password, and the same one
      on the server in `/opt/agenttape/.env`:

      SITE_REVALIDATE_URL=https://agenttape.com/api/revalidate
      SITE_REVALIDATE_SECRET=<the same password>

### Finding agents needs nobody

- **Open-source agents:** judged by rules, from GitHub and the package
  registries, all day.
- **Closed-source agents:** once a day the server reads the homepages of
  popular AI websites. One that plainly calls its product an AI agent is
  listed. Unsure ones stay off the site and are read again every week.
- **No AI model is called** to do any of this, so it costs nothing.

If you are curious, this prints what the rules are unsure about. Only
someone with access to the server can see it:

    docker compose -f infra/cloud/docker-compose.cloud.yml exec discovery python -m discovery.review

To overrule the rules, edit `known_sites.json` (websites) or
`known_projects.json` (GitHub projects) in `apps/discovery/src/discovery/`.
Suggestions from other people come in as GitHub issues, through the form
linked in the site's footer.

The only paid AI call left is the short text for each index's weekly
report, a few cents a month. Without `ANTHROPIC_API_KEY` in the server's
`.env` a plain summary is used instead.

### Clean-ups run on 1 January

You approved all four. A copy of the affected data from before them is on
the server in `~/backups/before-cleanup-2027-01-01.json`.

- 4,618 benchmark scores that were really prices or percentages.
- Downloads credited to the wrong projects, and 28 duplicates hidden.
- 1,515 listings that aren't agents taken out of the rankings. Their
  pages still work.
- 13 closed-source agents added, such as Devin and GitHub Copilot.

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

A first build takes a few minutes; after that, seconds for most changes. If you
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

- [ ] **Vercel plan:** if the site is on the free Hobby plan, its terms
      allow non-commercial use only. Showing ads needs Pro, at $20 a month.
      Decide before reapplying to AdSense.
- [ ] **Publish the ratings and usage article.** Held in
      `docs/articles/top-rated-vs-most-used-ai-models.mdx`, off the site.
      Its traffic figures need redoing from OpenRouter's official feed
      first, which needs the API key.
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
