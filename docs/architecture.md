# AgentTape architecture

## Finding agents

`discovery` answers two questions: what is out there, and is it an agent?
Until December 2026 it got both wrong. Its GitHub searches read 30 results
each and stopped after 200 in total, projects were judged on whatever
scrap of text came with them, and a rejection was for good. OpenHands,
Aider, Goose and about 60 other well-known agents were missing, while
model files, courses and reading lists were listed.

**What is out there** (`apps/discovery/src/discovery/scouts/`)

- `github_sweep`, daily: every GitHub project with 500 or more stars that
  mentions agents or MCP in its name, description or topics, and with
  2,000 or more that mentions them in its readme or is an assistant.
  GitHub returns at most 1,000 results per search, so it walks down by
  star count.
- `github_new`, every 30 minutes: projects created in the last 7 or 30
  days that people have started to notice.
- `known_projects`, daily: the hand-checked list, looked up by name.
- npm, PyPI, MCP registries, arXiv and Hacker News, for what the GitHub
  searches don't reach.

**Is it an agent?**

1. `vet.py` looks up anything it hasn't judged before, 50 projects per
   request, and fetches the readme when the description doesn't settle it.
2. `listing.py` decides. We list agents, frameworks for building agents,
   and MCP servers. Tools *for* agents, skill packs, courses, reading
   lists, benchmarks, forks and archived projects stay out. Projects with
   under 10 stars, with many stars and almost no forks, or new and named
   like a famous agent, wait and are looked at again.
3. `known_projects.json` holds hand-checked answers and overrules the
   rules.
4. Only what passes goes to the database. `promoter.py` lists the most
   popular first, 50 per update. A project rejected in the past is
   reopened when it passes.

Answers are remembered in Redis for 1 to 30 days. Raise `RULES` in
`listing.py` after changing a rule and everything is judged again.

**How we notice a miss.** `python -m discovery.review` prints two lists,
from Redis only: apps with heavy OpenRouter traffic that match no listing,
and projects with 10,000 or more stars that the rules can't place. Settle
them in `openrouter_apps.json` or `known_projects.json`.
`tests/labelled_projects.jsonl` has about 300 real projects sorted by hand,
and the tests fail if a rule change starts missing agents or letting other
things in.

## Three ingestion tiers

Once an agent is admitted, signals refresh on a tiered cadence to balance
freshness against rate limits:

- **fast (~30s)** — mention velocity (HN, X, Discord), live download
  counters, trending API hits. Drives the "ticker" feel.
- **medium (~5–15min)** — GitHub stars/forks/issues, Hugging Face
  downloads, npm/PyPI weekly counts. Most index movement comes from here.
- **slow (~6–24h)** — benchmark scores, release notes, dependency graph,
  README diffs. Heavy queries, only worth running periodically.

Each tier is its own scheduler inside `ingestion`, so a slow benchmark
refresh can never starve the fast tape.

## Redis pub/sub fan-out

Workers never push to clients directly. `ingestion` and `scoring` publish
JSON ticks to Redis channels (`tape:ticks`, `tape:index`, `tape:admissions`).
`realtime` subscribes once per replica, multiplexes onto open WebSocket /
SSE connections, and applies per-client backpressure. Write rate is
decoupled from connection count: 100k viewers cost the workers nothing,
and `realtime` scales on connection load alone.

## Separate services

`discovery`, `ingestion`, and `scoring` have **independent failure modes**
and **independent scaling axes**. Discovery is bursty and network-bound;
ingestion is bound by per-source rate limits and scales by partitioning
sources; scoring is CPU-bound and read-heavy on Postgres. Splitting them
lets each one fail, restart, and scale on its own terms.
