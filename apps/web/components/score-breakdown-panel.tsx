"use client";

import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { cn } from "@/lib/utils";
import { api, type AgentDetail, type SignalSeries } from "@/lib/api-client";
import { LoadError } from "@/components/load-error";
import { Sparkline } from "@/components/sparkline";

// One panel that does what three did:
//
//   • Score breakdown chart (time-series of headline + pillars)
//   • Pillar contributions (which signals fed each pillar, with the
//     scaled numbers that produced the score)
//   • 24h "what moved" deltas (now a badge on each pillar header)
//
// The previous design split these across separate cards, which made
// readers compare the same data in three places. The unified panel
// lets you see history at the top and drill into the formula by
// clicking a pillar header — the full math trace appears inline.

const WINDOWS = [
  { v: "1d", label: "1d" },
  { v: "7d", label: "7d" },
  { v: "30d", label: "30d" },
  { v: "90d", label: "90d" },
  { v: "all", label: "All" },
] as const;
type Window = (typeof WINDOWS)[number]["v"];

// Pillar colours come from --pillar-* CSS tokens (globals.css). Same
// values feed pillar-bar, signal-chart and this chart — so reading any
// two of them side-by-side, the same colour means the same pillar.
const PILLAR_COLORS = {
  adoption: "hsl(var(--pillar-adoption))",
  quality: "hsl(var(--pillar-quality))",
  momentum: "hsl(var(--pillar-momentum))",
  community: "hsl(var(--pillar-community))",
  efficiency: "hsl(var(--pillar-efficiency))",
} as const;

const SERIES = [
  { key: "agent_score", label: "AgentScore", color: "hsl(var(--foreground))", width: 2.5 },
  { key: "adoption", label: "Adoption", color: PILLAR_COLORS.adoption, width: 1.5 },
  { key: "quality", label: "Quality", color: PILLAR_COLORS.quality, width: 1.5 },
  { key: "momentum", label: "Momentum", color: PILLAR_COLORS.momentum, width: 1.5 },
  { key: "community", label: "Community", color: PILLAR_COLORS.community, width: 1.5 },
  // Models only; the chart leaves it out for applications.
  { key: "efficiency", label: "Efficiency", color: PILLAR_COLORS.efficiency, width: 1.5 },
] as const;

// Mirror of the unified scoring formula in apps/scoring. Anchors must
// match compute.py exactly; if either side moves, both must move.
const ANCHORS: Record<string, number> = {
  github_stars: 1_000,
  github_forks: 200,
  github_contributors: 30,
  github_commits_7d: 50,
  github_mentions_7d: 20,
  hf_downloads_30d: 100_000,
  hf_likes: 200,
  npm_weekly: 1_000,
  pypi_monthly: 10_000,
  hn_mentions_7d: 10,
  hn_points_7d: 100,
  reddit_mentions_7d: 10,
  reddit_points_7d: 100,
  bluesky_mentions_7d: 10,
  stackoverflow_questions_7d: 5,
  producthunt_upvotes: 100,
  arxiv_citations: 100,
  // Migration 0007 anchors — keep in lock-step with scoring/compute.py.
  docker_pulls_30d: 100_000,
  crates_downloads_90d: 10_000,
  github_releases_90d: 6,
  github_issue_close_rate_30d: 100,
  wikipedia_views_30d: 100_000,
  discord_members: 5_000,
  google_trends_score: 30,
  // Migration 0008 anchors.
  openrouter_token_volume_30d: 100_000_000,
  openrouter_app_tokens_30d: 100_000_000,
  github_first_response_hours_30d: 24,
  // Migration 0010 — tech-news mentions (GDELT). Anchor bumped from
  // 5 to 30 when GDELT replaced the 7-feed RSS scan as the primary
  // producer (much wider corpus → higher typical counts).
  news_mentions_30d: 30,
  // Migration 0011 — Mastodon public-search mentions.
  mastodon_mentions_7d: 5,
  // Migration 0014 — foundation-model Community.
  lmarena_votes: 3_000,
  hf_derivative_models: 100,
};

const APPLICATION_PILLARS = {
  adoption: [
    "github_stars",
    "hf_downloads_30d",
    "npm_weekly",
    "pypi_monthly",
    "mcp_registry_listed",
    "stackoverflow_questions_7d",
    "producthunt_upvotes",
    "docker_pulls_30d",
    "crates_downloads_90d",
    "news_mentions_30d",
    "openrouter_app_tokens_30d",
  ],
  quality: [
    "benchmark_score",
    "github_issue_close_rate_30d",
    "github_first_response_hours_30d",
  ],
  momentum: [
    "github_stars",
    "hf_downloads_30d",
    "npm_weekly",
    "pypi_monthly",
    "hn_mentions_7d",
    "reddit_mentions_7d",
    "bluesky_mentions_7d",
    "mastodon_mentions_7d",
    "github_releases_90d",
    "google_trends_score",
  ],
  community: [
    "github_contributors",
    "github_forks",
    "hn_points_7d",
    "reddit_points_7d",
    "bluesky_mentions_7d",
    "mastodon_mentions_7d",
    "hf_likes",
    "discord_members",
  ],
};

// Price is scored against the cheapest equally good model and not on a
// fixed scale (ValueFrontier in compute.py), so the panel shows these
// readings raw, without a per-signal 0-100 value.
const FM_EFFICIENCY = [
  "aa_cost_per_task",
  "openrouter_price_blended",
  "output_tokens_per_second",
];

const FOUNDATION_MODEL_PILLARS = {
  adoption: [
    "hf_downloads_30d",
    "hn_mentions_7d",
    "reddit_mentions_7d",
    "bluesky_mentions_7d",
    "mastodon_mentions_7d",
    "github_stars",
    "github_mentions_7d",
    "wikipedia_views_30d",
    "openrouter_token_volume_30d",
    // Repos calling this model — the most direct answer to "how
    // widely have application developers adopted this model".
    "github_repos_using_model",
    "news_mentions_30d",
  ],
  quality: ["benchmark_score"],
  momentum: [
    "hf_downloads_30d",
    "hn_mentions_7d",
    "reddit_mentions_7d",
    "bluesky_mentions_7d",
    "mastodon_mentions_7d",
    "github_mentions_7d",
    "google_trends_score",
  ],
  // COMMUNITY_GROUPS_FOUNDATION_MODEL in compute.py: LMArena voters,
  // and builders on the open weights.
  community: ["lmarena_votes", "hf_derivative_models", "hf_likes", "github_contributors"],
};

const SOURCE_LABELS: Record<string, string> = {
  github_stars: "GitHub stars",
  github_forks: "GitHub forks",
  github_commits_7d: "Commits (7d)",
  github_contributors: "Contributors",
  github_mentions_7d: "GitHub mentions (7d)",
  github_releases_90d: "GitHub releases (90d)",
  github_issue_close_rate_30d: "Issue close rate (30d)",
  github_first_response_hours_30d: "Median first-response hours (30d)",
  github_repos_using_model: "GitHub repos using this model",
  openrouter_token_volume_30d: "OpenRouter tokens (30d)",
  openrouter_app_tokens_30d: "OpenRouter tokens sent (30d)",
  hf_downloads_30d: "HF downloads (30d)",
  hf_likes: "HF likes",
  hf_trending_rank: "HF trending rank",
  npm_weekly: "npm weekly installs",
  pypi_monthly: "PyPI monthly installs",
  mcp_registry_listed: "MCP registry listing",
  hn_points_7d: "HN points (7d)",
  hn_mentions_7d: "HN mentions (7d)",
  reddit_points_7d: "Reddit points (7d)",
  reddit_mentions_7d: "Reddit mentions (7d)",
  bluesky_mentions_7d: "Bluesky mentions (7d)",
  stackoverflow_questions_7d: "SO questions (7d)",
  producthunt_upvotes: "Product Hunt upvotes",
  docker_pulls_30d: "Docker Hub pulls",
  crates_downloads_90d: "Crates.io downloads (90d)",
  wikipedia_views_30d: "Wikipedia views (30d)",
  discord_members: "Discord members",
  google_trends_score: "Google Trends",
  benchmark_score: "Benchmark score",
  arxiv_citations: "arXiv citations",
  news_mentions_30d: "Tech-news mentions (30d)",
  mastodon_mentions_7d: "Mastodon mentions (7d)",
  lmarena_votes: "LMArena votes",
  hf_derivative_models: "Models built on it (HF)",
  aa_cost_per_task: "Cost per benchmark task ($)",
  openrouter_price_blended: "Blended price ($/M tokens)",
  output_tokens_per_second: "Output speed (tokens/s)",
};

// Each signal has prerequisites on the agent record. github_stars
// can only ever exist if the agent has a github_repo; hf_downloads
// requires an HF org or model id; npm_weekly requires an npm package.
// We surface this distinction in the UI: "Not yet on file" means
// ingestion will pick it up, "Not applicable" means it never will.
function applicabilityFor(source: string, agent: AgentDetail): boolean {
  switch (source) {
    case "github_stars":
    case "github_forks":
    case "github_commits_7d":
    case "github_contributors":
    case "github_mentions_7d":
      return Boolean(agent.github_repo);
    case "hf_downloads_30d":
    case "hf_likes":
    case "hf_trending_rank":
    case "hf_derivative_models":
      return Boolean(agent.hf_org || (agent.hf_model_ids && agent.hf_model_ids.length > 0));
    case "npm_weekly":
      return Boolean(agent.package_names && (agent.package_names as Record<string, unknown>).npm);
    case "pypi_monthly":
      return Boolean(agent.package_names && (agent.package_names as Record<string, unknown>).pypi);
    case "arxiv_citations":
      return Boolean(agent.arxiv_ids && agent.arxiv_ids.length > 0);
    // Only the busiest apps on OpenRouter are published, so a missing
    // reading isn't one we're waiting for.
    case "openrouter_app_tokens_30d":
      return false;
    case "mcp_registry_listed":
      return agent.discovered_via === "mcp_registry";
    // Benchmark, HN/Reddit/Bluesky/SO/PH mentions: applicable to
    // anything with a name (everyone has a name).
    case "benchmark_score":
    case "hn_mentions_7d":
    case "hn_points_7d":
    case "reddit_mentions_7d":
    case "reddit_points_7d":
    case "bluesky_mentions_7d":
    case "stackoverflow_questions_7d":
    case "producthunt_upvotes":
      return true;
    default:
      return true;
  }
}

const NO_SIGNALS: SignalSeries[] = [];

interface Props {
  slug: string;
  agent: AgentDetail;
  // null when the server couldn't fetch them; the panel then fetches
  // them itself rather than showing "no signals".
  signals: SignalSeries[] | null;
  initialBenchmarks: Awaited<ReturnType<typeof api.agentBenchmarks>> | null;
}

export function ScoreBreakdownPanel({
  slug,
  agent,
  signals: initialSignals,
  initialBenchmarks,
}: Props) {
  const [window, setWindow] = useState<Window>("all");
  // Multi-open accordion: opening one pillar leaves any others
  // already open in place. Adoption is open by default so the
  // first read shows real signal data, not just collapsed rows.
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set(["adoption"]));
  const toggleExpanded = (key: string) =>
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  const signalsQuery = useQuery({
    queryKey: ["agent-signals", slug, "30d"],
    queryFn: () => api.agentSignals(slug, { window: "30d" }),
    initialData: initialSignals ?? undefined,
    staleTime: 5 * 60_000,
  });
  const signals = signalsQuery.data ?? NO_SIGNALS;

  const {
    data: history,
    isError: historyFailed,
    isFetching: historyFetching,
    refetch: retryHistory,
  } = useQuery({
    queryKey: ["score-history", slug, window],
    queryFn: () => api.agentScoreHistory(slug, window),
  });

  // Benchmarks live in their own table (benchmark_results) on the
  // backend, not in the signals stream. Without this the Quality
  // pillar display showed "0 signals" while the stored Quality score
  // was non-null — same data, different fetch path. Pull benchmarks
  // separately and project them into the signal-state map under the
  // synthetic "benchmark_score" source name so the rest of the
  // breakdown UI treats them as a normal Quality signal.
  const { data: benchmarks } = useQuery({
    queryKey: ["agent-benchmarks", slug],
    queryFn: () => api.agentBenchmarks(slug),
    initialData: initialBenchmarks ?? undefined,
    staleTime: 5 * 60_000,
  });

  const points = (history ?? []).map((p) => ({
    t: new Date(p.captured_at).getTime(),
    agent_score: p.agent_score,
    adoption: p.adoption,
    quality: p.quality,
    momentum: p.momentum,
    community: p.community,
    efficiency: p.efficiency,
  }));

  // "24 hours ago" is unknown until the page is running in the browser.
  // The server's HTML can be hours old, and a different answer here made
  // React discard that HTML and redraw the page.
  const [dayAgo, setDayAgo] = useState<number | null>(null);
  useEffect(() => setDayAgo(Date.now() - 24 * 60 * 60 * 1000), []);

  // The scorer writes a row only when a score changes, so the last row
  // before the cutoff is what the pillars read a day ago.
  const pillarsDayAgo =
    dayAgo == null ? undefined : points.filter((p) => p.t <= dayAgo).at(-1);
  const pillarDelta = (key: PillarKey) => {
    const now = agent.score?.[key];
    const then = pillarsDayAgo?.[key];
    return now != null && then != null ? now - then : null;
  };

  const isModel = agent.entity_kind === "foundation_model";
  const pillarMap =
    isModel
      ? FOUNDATION_MODEL_PILLARS
      : APPLICATION_PILLARS;

  // Latest reading per signal source + 24h-old reading for delta.
  // Benchmarks are merged in here so Quality reads as a real signal.
  const sigState = useMemo(
    () => buildSignalState(signals, benchmarks ?? [], dayAgo),
    [signals, benchmarks, dayAgo],
  );

  // Time-series of raw values per source — fuels the per-signal
  // sparkline that replaces the old standalone /signals chart panel.
  // Sorted by capture time so the sparkline reads left-to-right.
  const sigSeriesBySource = useMemo(() => {
    const out = new Map<string, number[]>();
    for (const s of signals) {
      const sorted = [...(s.points ?? [])].sort(
        (a, b) =>
          new Date(a.captured_at).getTime() - new Date(b.captured_at).getTime(),
      );
      out.set(s.source, sorted.map((p) => p.value));
    }
    // Benchmark sparkline = mean of latest score per benchmark, time-
    // ordered. Each benchmark contributes one point per capture.
    const bms = (benchmarks ?? []).slice().sort(
      (a, b) =>
        new Date(a.captured_at).getTime() - new Date(b.captured_at).getTime(),
    );
    if (bms.length > 0) {
      const series = bms.map((b) =>
        b.max_score && b.max_score > 0 ? (b.score / b.max_score) * 100 : b.score,
      );
      out.set("benchmark_score", series);
    }
    return out;
  }, [signals, benchmarks]);

  // A reading on file settles it: foundation models get Hub signals
  // through OpenRouter's repo link, not through hf_model_ids.
  const applicabilityFn = (s: string) =>
    sigState.has(s) || applicabilityFor(s, agent);
  const rows: PillarRow[] = [
    buildPillar("Adoption", "adoption", agent.score?.adoption, pillarDelta("adoption"), pillarMap.adoption, sigState, false, applicabilityFn),
    buildPillar("Quality", "quality", agent.score?.quality, pillarDelta("quality"), pillarMap.quality, sigState, false, applicabilityFn),
    buildPillar("Momentum", "momentum", agent.score?.momentum, pillarDelta("momentum"), pillarMap.momentum, sigState, true, applicabilityFn),
    buildPillar("Community", "community", agent.score?.community, pillarDelta("community"), pillarMap.community, sigState, false, applicabilityFn),
    ...(isModel
      ? [buildPillar("Efficiency", "efficiency", agent.score?.efficiency, pillarDelta("efficiency"), FM_EFFICIENCY, sigState, false, applicabilityFn)]
      : []),
  ];

  return (
    <section className="rounded-md border border-border bg-card">
      <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
        <div>
          <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
            Score breakdown
          </div>
          <div className="text-[11px] text-muted-foreground">
            The score and its pillars over time. Open a pillar to see the
            signals behind it.
          </div>
        </div>
        <div className="inline-flex rounded-md border border-border bg-background p-0.5">
          {WINDOWS.map((w) => (
            <button
              key={w.v}
              type="button"
              onClick={() => setWindow(w.v)}
              className={cn(
                "rounded-sm px-2.5 py-1 text-[11px] font-mono uppercase tracking-wider transition-colors",
                window === w.v
                  ? "bg-subtle text-foreground"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              {w.label}
            </button>
          ))}
        </div>
      </div>

      <div className="px-2 py-3">
        {historyFailed ? (
          <LoadError onRetry={() => void retryHistory()} retrying={historyFetching} />
        ) : history === undefined ? (
          // History loads in the browser. Until it arrives (and in the
          // server-rendered HTML) hold the chart's space rather than
          // claiming there's no history, which every agent page used
          // to say before the chart filled in.
          <div className="h-[300px] animate-pulse rounded-sm bg-muted/30" aria-hidden />
        ) : points.length < 2 ? (
          <div className="px-4 py-12 text-center text-xs text-muted-foreground">
            Not enough score history in this window yet — try a wider one.
          </div>
        ) : (
          <ResponsiveContainer width="100%" height={300}>
            <LineChart data={points} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
              <CartesianGrid stroke="hsl(var(--border))" strokeDasharray="3 3" vertical={false} />
              <XAxis
                dataKey="t"
                type="number"
                domain={["dataMin", "dataMax"]}
                tickFormatter={(t) => formatTick(t as number, window)}
                stroke="hsl(var(--muted-foreground))"
                fontSize={10}
                tickLine={false}
                axisLine={false}
                minTickGap={32}
              />
              <YAxis
                domain={[0, 100]}
                stroke="hsl(var(--muted-foreground))"
                fontSize={10}
                tickLine={false}
                axisLine={false}
                width={28}
              />
              <Tooltip
                contentStyle={{
                  background: "hsl(var(--card))",
                  border: "1px solid hsl(var(--border))",
                  borderRadius: 6,
                  fontSize: 12,
                }}
                labelFormatter={(t) =>
                  new Date(t as number).toLocaleString(undefined, {
                    month: "short",
                    day: "numeric",
                    hour: "2-digit",
                    minute: "2-digit",
                  })
                }
                formatter={(v, name) => {
                  const num = typeof v === "number" ? v : null;
                  return [num == null ? "—" : num.toFixed(1), name as string];
                }}
                isAnimationActive={false}
              />
              <Legend iconType="line" wrapperStyle={{ fontSize: 10, paddingTop: 8 }} />
              {SERIES.filter((s) => isModel || s.key !== "efficiency").map((s) => (
                <Line
                  key={s.key}
                  type="monotone"
                  dataKey={s.key}
                  name={s.label}
                  stroke={s.color}
                  strokeWidth={s.width}
                  dot={false}
                  isAnimationActive={false}
                  connectNulls
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        )}
      </div>

      <div className="border-t border-border">
        <div className="border-b border-border px-4 py-2 font-mono text-[10px] uppercase tracking-[0.18em] text-muted-foreground">
          Pillar contributions
        </div>
        <ul className="divide-y divide-border">
          {rows.map((r) => {
            const open = expanded.has(r.key);
            return (
              <li key={r.key}>
                <button
                  type="button"
                  onClick={() => toggleExpanded(r.key)}
                  className="flex w-full items-center gap-2 px-3 py-2.5 text-left hover:bg-subtle/50 sm:gap-3 sm:px-4"
                >
                  <ChevronRight
                    className={cn(
                      "h-3.5 w-3.5 shrink-0 text-muted-foreground transition-transform",
                      open && "rotate-90",
                    )}
                  />
                  {/* Label width relaxed on mobile so a long pillar
                      ("Community") doesn't collide with the score
                      number to its right. */}
                  <span className="shrink-0 font-mono text-[11px] uppercase tracking-wider text-muted-foreground w-20 sm:w-24">
                    {r.label}
                  </span>
                  <span className="num shrink-0 text-base font-semibold w-14 sm:w-16">
                    {r.score == null ? "Unrated" : r.score.toFixed(1)}
                  </span>
                  {/* Signal count is informative but not critical;
                      hide on phones to keep the row free for the
                      delta. Reappears above 640px. */}
                  <span className="hidden text-[11px] text-muted-foreground sm:inline">
                    {signalsQuery.data ? `${r.contributing.length}/${r.total} signals` : ""}
                  </span>
                  {r.delta24h != null && Math.abs(r.delta24h) >= 0.005 && (
                    <span
                      className={cn(
                        "ml-auto shrink-0 font-mono text-xs",
                        r.delta24h > 0 ? "text-gain" : "text-loss",
                      )}
                    >
                      {r.delta24h > 0 ? "+" : ""}
                      {r.delta24h.toFixed(2)}{" "}
                      <span className="hidden sm:inline">24h</span>
                    </span>
                  )}
                </button>
                {open && (
                  <div className="border-t border-border bg-subtle/30 px-4 py-3 text-sm">
                    {signalsQuery.isError && r.contributing.length === 0 ? (
                      <LoadError
                        onRetry={() => void signalsQuery.refetch()}
                        retrying={signalsQuery.isFetching}
                      />
                    ) : signalsQuery.isLoading ? (
                      <p className="text-muted-foreground">Loading signals…</p>
                    ) : r.contributing.length === 0 ? (
                      <p className="text-muted-foreground">
                        No signals on file for this pillar yet.
                        {r.score == null
                          ? " Until one arrives it counts at 0.75 × the typical score."
                          : null}
                      </p>
                    ) : (
                      <>
                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                          {r.contributing.map((c) => {
                            const series = sigSeriesBySource.get(c.source) ?? [];
                            // Level-vs-rate label disambiguation.
                            // The same source (e.g. github_stars) can
                            // appear under both Adoption and Momentum;
                            // under Adoption we read the current level,
                            // under Momentum the 7-day growth rate. The
                            // shared SOURCE_LABEL hid that distinction.
                            const baseLabel = SOURCE_LABELS[c.source] ?? c.source;
                            const label =
                              r.key === "momentum"
                                ? `${baseLabel} (7-day growth)`
                                : baseLabel;
                            return (
                              <div
                                key={c.source}
                                className="rounded-sm border border-border bg-card px-3 py-2"
                              >
                                <div className="flex items-center justify-between">
                                  <span className="text-foreground/85">
                                    {label}
                                  </span>
                                  {c.delta24h != null && c.delta24h !== 0 && (
                                    <span
                                      className={cn(
                                        "font-mono text-xs",
                                        c.delta24h > 0 ? "text-gain" : "text-loss",
                                      )}
                                    >
                                      {c.delta24h > 0 ? "+" : ""}
                                      {c.delta24hPctLabel}
                                    </span>
                                  )}
                                </div>
                                <div className="mt-1 flex items-baseline justify-between text-xs text-muted-foreground">
                                  <span className="num">
                                    {c.raw_label}
                                  </span>
                                  {c.scaled_label && (
                                    <span className="num">→ {c.scaled_label}</span>
                                  )}
                                </div>
                                <Sparkline
                                  values={series}
                                  width={220}
                                  height={28}
                                  className="mt-1.5 w-full"
                                  strokeWidth={1.25}
                                />
                              </div>
                            );
                          })}
                        </div>
                      </>
                    )}
                    {/* Signals with no data, folded away. Listed in
                        full and open by default, these two paragraphs
                        were the same wording on every agent page and
                        most of what a reader saw on a thinly-covered
                        one. */}
                    {r.missing.length + r.not_applicable.length > 0 && (
                      <details className="mt-3 text-[11px] text-muted-foreground">
                        <summary className="cursor-pointer select-none hover:text-foreground">
                          {r.missing.length + r.not_applicable.length} other{" "}
                          {r.missing.length + r.not_applicable.length === 1
                            ? "signal"
                            : "signals"}{" "}
                          with no data
                        </summary>
                        {r.missing.length > 0 && (
                          <p className="mt-2">
                            <span className="text-foreground/70">No reading yet:</span>{" "}
                            {r.missing.map((s) => SOURCE_LABELS[s] ?? s).join(", ")}
                          </p>
                        )}
                        {r.not_applicable.length > 0 && (
                          <p className="mt-1">
                            <span className="text-foreground/70">
                              Doesn&apos;t apply to this agent:
                            </span>{" "}
                            {r.not_applicable
                              .map((s) => SOURCE_LABELS[s] ?? s)
                              .join(", ")}
                          </p>
                        )}
                      </details>
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      </div>
    </section>
  );
}

// ----------------------------------------------------------- helpers

interface SignalState {
  latest: number;
  prior24h: number | null;
}

type BenchmarkRow = {
  benchmark_id: string;
  benchmark_name: string;
  captured_at: string;
  score: number;
  max_score: number | null;
};

function buildSignalState(
  signals: SignalSeries[],
  benchmarks: BenchmarkRow[],
  cutoff: number | null,
): Map<string, SignalState> {
  const out = new Map<string, SignalState>();
  for (const s of signals) {
    if (!s.points || s.points.length === 0) continue;
    const sorted = [...s.points].sort(
      (a, b) =>
        new Date(a.captured_at).getTime() - new Date(b.captured_at).getTime(),
    );
    const latest = sorted.at(-1)!;
    const olderPts =
      cutoff == null
        ? []
        : sorted.filter((p) => new Date(p.captured_at).getTime() <= cutoff);
    const prior = olderPts.length > 0 ? olderPts.at(-1)!.value : null;
    out.set(s.source, { latest: latest.value, prior24h: prior });
  }
  // Benchmarks → synthetic "benchmark_score" signal. Mirrors the
  // backend formula in scoring/compute._agent_benchmark_score: each
  // benchmark normalised against its own max_score, then averaged.
  // That way the panel's "1/2 signals" count and headline maths line
  // up with what the scoring service actually computed.
  if (benchmarks.length > 0) {
    const latestPerBm = new Map<string, BenchmarkRow>();
    for (const b of benchmarks) {
      const prev = latestPerBm.get(b.benchmark_id);
      if (
        !prev ||
        new Date(b.captured_at).getTime() > new Date(prev.captured_at).getTime()
      ) {
        latestPerBm.set(b.benchmark_id, b);
      }
    }
    const normalized = Array.from(latestPerBm.values()).map((b) =>
      b.max_score && b.max_score > 0 ? (b.score / b.max_score) * 100 : b.score,
    );
    if (normalized.length > 0) {
      const mean = normalized.reduce((a, b) => a + b, 0) / normalized.length;
      out.set("benchmark_score", { latest: mean, prior24h: null });
    }
  }
  return out;
}

function logScale(v: number, anchor: number): number {
  if (v < 0) v = 0;
  return Math.min(100, (50 * Math.log10(v + 1)) / Math.log10(anchor + 1));
}

function scaleSignal(source: string, value: number): number | null {
  if (source === "benchmark_score") {
    return Math.max(0, Math.min(100, value));
  }
  if (source === "mcp_registry_listed") {
    return value > 0 ? 75 : 0;
  }
  const anchor = ANCHORS[source];
  if (anchor == null) return null;
  return logScale(value, anchor);
}

function formatCount(n: number): string {
  const a = Math.abs(n);
  if (a >= 1e12) return `${(n / 1e12).toFixed(1)}T`;
  if (a >= 1e9) return `${(n / 1e9).toFixed(1)}B`;
  if (a >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (a >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  if (Number.isInteger(n)) return String(n);
  return n.toFixed(2);
}

function formatTick(t: number, window: Window): string {
  const d = new Date(t);
  if (window === "1d") {
    return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  }
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

interface ContribRow {
  source: string;
  raw_label: string;
  scaled_label: string | null;
  delta24h: number | null;
  delta24hPctLabel: string;
}

interface PillarRow {
  label: string;
  key: string;
  score: number | null | undefined;
  total: number;
  contributing: ContribRow[];
  missing: string[];          // applicable but no reading yet
  not_applicable: string[];   // agent doesn't have the prerequisite
  delta24h: number | null;
}

type PillarKey = "adoption" | "quality" | "momentum" | "community" | "efficiency";

function buildPillar(
  label: string,
  key: PillarKey,
  score: number | null | undefined,
  delta24h: number | null,
  sources: string[],
  sigState: Map<string, SignalState>,
  isMomentum: boolean,
  isApplicable: (source: string) => boolean,
): PillarRow {
  const contributing: ContribRow[] = [];
  const missing: string[] = [];
  const not_applicable: string[] = [];

  for (const s of sources) {
    const state = sigState.get(s);
    if (!state) {
      // No reading on file. Distinguish "applicable but not yet
      // ingested" from "this agent has no prerequisite for this
      // signal" — readers waiting for the former is fine, waiting
      // for the latter is futile.
      if (isApplicable(s)) {
        missing.push(s);
      } else {
        not_applicable.push(s);
      }
      continue;
    }
    const scaledValue = scaleSignal(s, state.latest);
    if (scaledValue == null && key === "efficiency") {
      contributing.push({
        source: s,
        raw_label: String(Number(state.latest.toPrecision(3))),
        scaled_label: null,
        delta24h: null,
        delta24hPctLabel: "",
      });
      continue;
    }
    if (scaledValue == null) {
      missing.push(s);
      continue;
    }
    const rawDelta =
      state.prior24h != null ? state.latest - state.prior24h : null;
    const pct =
      rawDelta != null && state.prior24h != null && state.prior24h !== 0
        ? (rawDelta / Math.abs(state.prior24h)) * 100
        : null;
    contributing.push({
      source: s,
      raw_label: isMomentum
        ? `${formatCount(state.latest)} now`
        : formatCount(state.latest),
      scaled_label: scaledValue.toFixed(1),
      delta24h: rawDelta,
      delta24hPctLabel:
        pct != null
          ? `${pct.toFixed(1)}%`
          : rawDelta != null
            ? `${formatCount(rawDelta)}`
            : "",
    });
  }

  return {
    label,
    key,
    score,
    total: sources.length,
    contributing,
    missing,
    not_applicable,
    delta24h,
  };
}
