import { Suspense } from "react";
import Link from "next/link";
import { api } from "@/lib/api-client";
import type { AgentSummary, IndexSummary, Mover } from "@/lib/api-client";
import { descriptionWithoutName, formatScore } from "@/lib/format";
import {
  CapabilityRail,
  CapabilityRailSkeleton,
  type CapabilityGroup,
} from "@/components/capability-rail";
import { DataStory } from "@/components/data-story";
import { IndexCard } from "@/components/index-card";
import { MoverChip } from "@/components/mover-chip";
import { ScoringChangeNote } from "@/components/scoring-change-note";
import { TickerTape } from "@/components/ticker-tape";
import { UpdateStatus } from "@/components/update-status";
import { isModelAlias, variantBaseSlug } from "@/lib/indexable";
import { INDEX_SUMMARIES } from "@/lib/index-summaries";
import { CAPABILITIES } from "@/lib/taxonomy";
import { cn } from "@/lib/utils";
import type { Metadata } from "next";

export const metadata: Metadata = {
  alternates: { canonical: "/" },
};

// The home page answers, in this order:
//   1) what is this, and why trust it      (hero)
//   2) what's best right now               (top models, top agents)
//   3) something you'd tell a colleague    (the data story)
//   4) what should I use for X             (capability rail)
//   5) what changed                        (movers)
//   6) the wider market                    (indexes)
//
// It used to open with an auto-written headline about the day's biggest
// score move, which was almost always a repo nobody had heard of whose
// first readings had just arrived.

// The data changes every 15 minutes at most. The page throws when the API is down (see below) so
// the last good copy keeps being served.
export const revalidate = 300;

const EMPTY_AGENTS_PAGE = { items: [], total: 0, limit: 30, offset: 0 };

export default async function HomePage() {
  // Fan out; each call may fail on its own without taking the page down.
  const [modelsPage, agentsPage, indexes, movers24h] = await Promise.all([
    api
      .listAgents({ sort: "score", limit: 30, entity_kind: "foundation_model" })
      .catch(() => EMPTY_AGENTS_PAGE),
    api
      .listAgents({ sort: "score", limit: 15, entity_kind: "application" })
      .catch(() => EMPTY_AGENTS_PAGE),
    api.listIndexes().catch(() => []),
    api.movers("1d", 60).catch(() => []),
  ]);

  // Either ranking missing makes the page pointless. At runtime,
  // throwing keeps the previous cached HTML; at build there is no
  // previous copy and throwing would fail the deploy.
  const BUILD = process.env.NEXT_PHASE === "phase-production-build";
  if ((modelsPage.items.length === 0 || agentsPage.items.length === 0) && !BUILD) {
    throw new Error("Home regen aborted: a top ranking came back empty");
  }

  // Skip billing tiers ("(batch)", "(free)") and "-latest" aliases, which
  // repeat a model already in the list.
  const models = modelsPage.items.filter((m) => !variantBaseSlug(m) && !isModelAlias(m));
  const agents = agentsPage.items;
  const tape = models.slice(0, 15).flatMap((m, i) => (agents[i] ? [m, agents[i]] : [m]));
  const gainers = balanceMovers(movers24h, (m) => m.delta > 0, "desc");
  const decliners = balanceMovers(movers24h, (m) => m.delta < 0, "asc");

  // Index sparklines and the capability rail stream in under <Suspense>
  // so their fetches don't hold up the first byte.
  return (
    <div>
      <TickerTape initial={tape} />

      <div className="container space-y-10 py-6 md:space-y-14 md:py-12">
        <section>
          <h1 className="editorial max-w-3xl text-3xl font-semibold leading-tight md:text-5xl md:leading-[1.05]">
            Which AI models and agents are actually worth using?
          </h1>
          <p className="mt-4 max-w-2xl text-base text-muted-foreground md:text-lg">
            We rank{" "}
            {agentsPage.total > 0 && modelsPage.total > 0 ? (
              <>
                <span className="num text-foreground">{agentsPage.total.toLocaleString("en-US")}</span>{" "}
                AI agents and{" "}
                <span className="num text-foreground">{modelsPage.total.toLocaleString("en-US")}</span>{" "}
                model listings
              </>
            ) : (
              "AI agents and models"
            )}{" "}
            on benchmarks, real use, price and upkeep. Nobody can pay for a
            place.{" "}
            <Link href="/methodology" className="text-primary hover:underline">
              How scoring works
            </Link>
          </p>
          <div className="mt-6 grid gap-4 md:mt-8 md:grid-cols-2">
            <Leaderboard
              title="Top models"
              items={models.slice(0, 8)}
              href="/models"
              linkLabel="All models"
            />
            <Leaderboard
              title="Top agents"
              items={agents.slice(0, 8)}
              href="/indexes/tape-100"
              linkLabel="Top 100 agents"
            />
          </div>
          <p className="mt-3 text-xs text-muted-foreground">
            Scores run from 0 to 100. Models and agents are scored differently,
            so don&apos;t compare one list with the other.{" "}
            <UpdateStatus className="whitespace-nowrap" />
          </p>
        </section>

        <DataStory />

        <section>
          <BigHead
            title="What do you need an agent for?"
            hint="The highest-scoring agents for each job."
            trailingHref="/sectors"
            trailingLabel="All sectors →"
          />
          <Suspense fallback={<CapabilityRailSkeleton />}>
            <CapabilityRailLoader />
          </Suspense>
        </section>

        <section>
          <BigHead
            title="Biggest moves today"
            hint="Change in AgentScore over 24 hours. New projects move most, because their first readings are still arriving."
            trailingHref="/trending"
            trailingLabel="All moves →"
          />
          <div className="grid gap-3 md:grid-cols-2">
            <MoverList title="Up" items={gainers} emptyHint="Nothing has risen in the last day." />
            <MoverList title="Down" items={decliners} emptyHint="Nothing has fallen in the last day." />
          </div>
        </section>

        <section>
          <BigHead
            title="Indexes"
            hint="Like a stock index: each one averages the scores of a fixed group, re-picked every Monday."
            trailingHref="/indexes"
            trailingLabel="All indexes →"
          />
          <Suspense fallback={<IndexesGridSkeleton count={Math.max(indexes.length, 6)} />}>
            <IndexesGrid indexes={indexes} />
          </Suspense>
          <ScoringChangeNote window="30d" className="mt-3 hidden sm:block" />
        </section>
      </div>
    </div>
  );
}

function Leaderboard({
  title,
  items,
  href,
  linkLabel,
}: {
  title: string;
  items: AgentSummary[];
  href: string;
  linkLabel: string;
}) {
  return (
    // min-w-0: without it a long description widens the grid past the screen.
    <div className="min-w-0 rounded-md border border-border bg-card">
      <div className="flex items-baseline justify-between border-b border-border px-4 py-3">
        <h2 className="text-sm font-semibold">{title}</h2>
        <Link href={href} className="text-xs text-primary hover:underline">
          {linkLabel} →
        </Link>
      </div>
      <ol>
        {items.length === 0 && (
          <li className="px-4 py-4 text-sm text-muted-foreground">
            Temporarily unavailable.
          </li>
        )}
        {items.map((a, i) => (
          <li
            key={a.id}
            // Five rows are enough on a phone; the full list is one tap away.
            className={cn(
              "flex items-center gap-3 border-t border-border px-4 py-2.5 first:border-t-0",
              i >= 5 && "hidden md:flex",
            )}
          >
            <span className="num w-5 shrink-0 text-right text-xs text-muted-foreground">
              {i + 1}
            </span>
            <Link
              href={`/agents/${a.slug}`}
              className="group min-w-0 flex-1"
            >
              <span className="block truncate text-sm font-medium group-hover:text-primary">
                {a.name}
              </span>
              <span className="block truncate text-xs text-muted-foreground">
                {summaryLine(a)}
              </span>
            </Link>
            <span className="num shrink-0 text-sm font-semibold">
              {formatScore(a.score?.agent_score)}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}

// ---------------------------------------------------------------- streamed sub-trees
//
// These render under <Suspense>. While their data is in flight Next
// streams the parent shell + skeleton fallbacks; the sub-tree HTML
// arrives as a follow-up chunk on the same response. Net effect on a
// cold render: TTFB drops from ~6s to ~2s when the backend is slow,
// because indexHistories and the capability rail no longer serialise
// behind the main Promise.all.

// What the row is, under its name. "pi" or "impeccable" means nothing on
// its own. Models get their price, since most names are familiar.
function summaryLine(a: AgentSummary): string | null {
  if (a.entity_kind !== "foundation_model") {
    return descriptionWithoutName(a.name, a.description);
  }
  const price = (v: unknown) =>
    typeof v === "number" && v > 0 ? `$${Number(v.toFixed(2))}` : null;
  const input = price(a.facts?.input_price_per_million);
  const output = price(a.facts?.output_price_per_million);
  return input && output ? `${input} in, ${output} out per million tokens` : null;
}

async function IndexesGrid({ indexes }: { indexes: IndexSummary[] }) {
  // One batched fetch covers all sparklines. Falls back to a fan-out
  // of per-slug calls if the /indexes/histories endpoint isn't
  // deployed yet (older API), so the Floor never goes blank waiting
  // on a backend deploy.
  let histBySlug: Record<string, number[]> = {};
  try {
    const all = await api.indexHistoriesAll("30d");
    for (const [slug, rows] of Object.entries(all)) {
      histBySlug[slug] = rows.map((r) => r.composite_value);
    }
  } catch {
    const indexHistories = await Promise.all(
      indexes.map((i) =>
        api
          .indexHistory(i.slug, "30d")
          .then((rows) => ({
            slug: i.slug,
            values: rows.map((r) => r.composite_value),
          }))
          .catch(() => ({ slug: i.slug, values: [] as number[] })),
      ),
    );
    histBySlug = Object.fromEntries(
      indexHistories.map((h) => [h.slug, h.values]),
    );
  }
  return (
    <>
      {/* Six chart cards run to two and a half phone screens. */}
      <ul className="rounded-md border border-border bg-card sm:hidden">
        {indexes.map((i) => (
          <li key={i.id} className="border-t border-border first:border-t-0">
            <Link href={`/indexes/${i.slug}`} className="flex items-center gap-3 px-4 py-2.5">
              <span className="min-w-0 flex-1">
                <span className="block text-sm font-medium">{i.name}</span>
                <span className="block truncate text-xs text-muted-foreground">
                  {INDEX_SUMMARIES[i.slug]}
                </span>
              </span>
              <span className="num shrink-0 text-sm font-semibold">
                {formatScore(i.composite_value)}
              </span>
            </Link>
          </li>
        ))}
      </ul>
      <div className="hidden gap-4 sm:grid sm:grid-cols-2 lg:grid-cols-3">
        {indexes.map((i) => (
          <IndexCard key={i.id} index={i} history={histBySlug[i.slug] ?? []} />
        ))}
      </div>
    </>
  );
}

function IndexesGridSkeleton({ count }: { count: number }) {
  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {Array.from({ length: count }).map((_, i) => (
        <div
          key={i}
          className="h-40 animate-pulse rounded-md border border-border bg-card"
        />
      ))}
    </div>
  );
}


// ----------------------------------------------- CapabilityRailLoader

// Loads top-3 apps per capability via /sectors/top. That endpoint
// runs a single ROW_NUMBER OVER (PARTITION BY tag_value) which is an
// order of magnitude cheaper than a 200-row /agents listing — the
// /agents query carries LATERAL joins and a global ranks subquery
// that dwarf the rail's actual data needs.
//
// Falls back to /agents + client-side grouping if /sectors/top errors
// (older API, transient 5xx). The fallback path is the slower one
// but keeps the rail rendering instead of going blank.
//
// Two failure modes worth distinguishing in the UI:
//
//   • Both paths failed → groups = null → "Top-agents rail unavailable"
//     with sector fallback links so the user can still browse.
//   • Fetch succeeded but no admitted agent has a capability tag →
//     groups = [] → "No listings yet".
async function CapabilityRailLoader() {
  let groups: CapabilityGroup[] | null = null;
  try {
    const top = await api.sectorsTop("capability", 3, "application");
    groups = top;
  } catch (primaryErr) {
    console.warn(
      "CapabilityRailLoader: /sectors/top failed, falling back to /agents",
      primaryErr,
    );
    try {
      const page = await api.listAgents({
        sort: "score",
        limit: 200,
        entity_kind: "application",
      });
      groups = groupAgentsByCapability(page.items, 3);
    } catch (fallbackErr) {
      console.error(
        "CapabilityRailLoader: fallback /agents failed",
        fallbackErr,
      );
      groups = null;
    }
  }
  return <CapabilityRail groups={groups} />;
}

const CAP_DISPLAY: Record<string, string> = Object.fromEntries(
  CAPABILITIES.map((c) => [c.slug, c.label]),
);

function groupAgentsByCapability(
  agents: AgentSummary[],
  topN: number,
): CapabilityGroup[] {
  // Bucket each agent under every capability tag it carries (an
  // agent can be tagged with up to two capabilities by the discovery
  // rules — it's fair for both to consider it). Within each bucket
  // we then take the highest-scoring topN. The input is already
  // score-sorted so a single linear pass is enough.
  const buckets = new Map<string, AgentSummary[]>();
  for (const a of agents) {
    const caps = (a.tags ?? []).filter((t) => t.kind === "capability");
    for (const t of caps) {
      const slug = t.value;
      if (!CAP_DISPLAY[slug]) continue;
      const bucket = buckets.get(slug) ?? [];
      if (bucket.length < topN) {
        bucket.push(a);
        buckets.set(slug, bucket);
      }
    }
  }
  return Array.from(buckets.entries()).map(([slug, items]) => ({
    value: slug,
    display_name:
      items[0]?.tags?.find(
        (t) => t.kind === "capability" && t.value === slug,
      )?.display_name ?? CAP_DISPLAY[slug],
    agents: items.map((a) => ({
      id: a.id,
      slug: a.slug,
      name: a.name,
      entity_kind: a.entity_kind,
      homepage_url: a.homepage_url,
      github_repo: a.github_repo,
      score: {
        agent_score: a.score?.agent_score ?? null,
        delta_24h: a.score?.delta_24h ?? null,
      },
    })),
  }));
}


// ---------------------------------------------------------------- helpers

// Balance a movers list across application + foundation_model so the
// home page never reads as models-only just because FM scores swing
// wider. Up to three of each kind enter the result, then we sort the
// combined set by signed delta so the largest move still leads.
//
// `pred` selects gainers vs decliners; `direction` picks the sort
// order ("desc" for biggest gain first, "asc" for biggest drop first).
function balanceMovers(
  movers: Mover[],
  pred: (m: Mover) => boolean,
  direction: "asc" | "desc",
): Mover[] {
  const filtered = movers.filter(pred);
  const sortFn = (a: Mover, b: Mover) =>
    direction === "desc" ? b.delta - a.delta : a.delta - b.delta;
  const apps = filtered
    .filter((m) => m.agent.entity_kind === "application")
    .sort(sortFn)
    .slice(0, 3);
  const fms = filtered
    .filter((m) => m.agent.entity_kind === "foundation_model")
    .sort(sortFn)
    .slice(0, 3);
  return [...apps, ...fms].sort(sortFn);
}


// Section heading: title, one-line hint,
// optional trailing action link.
function BigHead({
  title,
  hint,
  trailingHref,
  trailingLabel,
}: {
  title: string;
  hint?: string;
  trailingHref?: string;
  trailingLabel?: string;
}) {
  return (
    <div className="mb-4 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2">
      <div>
        <h2 className="editorial text-2xl font-semibold leading-tight md:text-3xl">
          {title}
        </h2>
        {hint && (
          <p className="mt-1 max-w-prose text-sm text-muted-foreground">
            {hint}
          </p>
        )}
      </div>
      {trailingHref && trailingLabel && (
        <Link
          href={trailingHref}
          className="text-xs font-mono uppercase tracking-wider text-primary hover:underline"
        >
          {trailingLabel}
        </Link>
      )}
    </div>
  );
}

function MoverList({
  title,
  items,
  emptyHint,
}: {
  title: string;
  items: { agent: { slug: string; name: string }; delta: number; score_now: number }[];
  emptyHint: string;
}) {
  return (
    <div className="rounded-md border border-border bg-card">
      <div className="flex items-center justify-between border-b border-border px-4 py-2">
        <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
          {title}
        </div>
      </div>
      <ul>
        {items.length === 0 && (
          <li className="px-4 py-4 text-xs text-muted-foreground">{emptyHint}</li>
        )}
        {items.map((m, i) => (
          <li
            key={m.agent.slug}
            // ``items-start`` so when a long name wraps to a second
            // line the score+chip still align to the top of the row.
            className={cn(
              "flex items-start gap-3 border-t border-border px-4 py-2.5 first:border-t-0",
              i >= 3 && "hidden md:flex",
            )}
          >
            <Link
              href={`/agents/${m.agent.slug}`}
              className="min-w-0 flex-1 break-words text-sm leading-snug hover:text-primary"
            >
              {m.agent.name}
            </Link>
            <span className="num shrink-0 text-sm font-semibold">
              {formatScore(m.score_now)}
            </span>
            <span className="shrink-0">
              <MoverChip delta={m.delta} unit="score" />
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
