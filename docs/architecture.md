# AgentTape architecture

## No seed list

AgentTape's product is *autonomous discovery* of AI agents — not a curated
catalog. A seed list would bias the index toward whatever the maintainers
already knew; the value proposition is the opposite: surface things you
haven't heard of yet, the moment they start to matter. The `discovery`
service continuously sweeps GitHub, Hugging Face, MCP registries, package
managers (npm/PyPI), arXiv, and Hacker News. Candidates that pass
admission criteria go straight into the live index. `make seed` is
deliberately a no-op so nobody gets in the habit of hand-feeding it.

## Three ingestion tiers

Once an agent is admitted, `ingestion` collects its signals in tiers, each
as often as the source allows (`apps/ingestion/src/ingestion/tiers.py`):

- **fast (15 min):** GitHub stars and forks, Hugging Face trending, model
  prices.
- **mentions (30 min):** Hacker News.
- **medium (1 h):** package downloads, issues, Bluesky and the rest.
- **slow (daily):** benchmarks, token traffic, search trends.

Each tier is its own scheduler, so a slow benchmark refresh can't hold up
the others. Readings wait in Redis.

## One update at a time

The database (Neon) is billed for the time it is awake, and one query
keeps it awake for five minutes. So all database work happens in one short
burst, every 15 minutes in the day and hourly overnight (UTC):

1. `ingestion` writes the waiting readings.
2. `scoring` recalculates every score and index.
3. `discovery` stores what its scouts found and admits new agents.
4. `api` saves a copy of everything the site shows, in memory and in Redis.

Each service starts when it sees that the one before has finished
(`cycle:*` keys in Redis). Web pages, the public API, search and live
connections are all served from the saved copy. The schedule, the monthly
budget and the Neon settings are described in `infra/cloud/README.md`,
"Updates and cost".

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
