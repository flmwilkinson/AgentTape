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
import {
  api,
  type AgentDetail,
  type BenchmarkResult,
  type MetricScore,
  type ScoreBreakdown,
  type SignalSeries,
} from "@/lib/api-client";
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

const PILLARS = ["adoption", "quality", "momentum", "community", "efficiency"] as const;
type PillarKey = (typeof PILLARS)[number];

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

const EXPLAIN: Record<PillarKey, { model: string; agent: string }> = {
  adoption: { model: "How much it's used.", agent: "How much it's used." },
  quality: {
    model: "The average of its test scores. Each is the percentage of other results it beats.",
    agent: "Test results, and how quickly maintainers deal with issues.",
  },
  momentum: {
    model: "Now compared with a week ago. 50 is no change, 100 is double.",
    agent: "Now compared with a week ago. 50 is no change, 100 is double.",
  },
  community: {
    model: "Votes on LMArena, and work built on its open weights.",
    agent: "Contributors, likes and mentions.",
  },
  efficiency: {
    model: "Price compared with equally good models, and speed.",
    agent: "",
  },
};

const SOURCE_LABELS: Record<string, string> = {
  github_stars: "GitHub stars",
  github_forks: "GitHub forks",
  github_contributors: "GitHub contributors",
  github_mentions_7d: "GitHub mentions (7 days)",
  github_releases_90d: "GitHub releases (90 days)",
  github_issue_close_rate_30d: "Issues closed (30 days)",
  github_first_response_hours_30d: "Time to first reply on issues",
  github_repos_using_model: "GitHub projects using it",
  openrouter_token_volume_30d: "OpenRouter traffic (30 days)",
  openrouter_app_tokens_30d: "OpenRouter traffic (30 days)",
  hf_downloads_30d: "Hugging Face downloads (30 days)",
  hf_likes: "Hugging Face likes",
  npm_weekly: "npm installs (week)",
  pypi_monthly: "PyPI installs (month)",
  mcp_registry_listed: "MCP registry listing",
  hn_points_7d: "Hacker News points (7 days)",
  hn_mentions_7d: "Hacker News mentions (7 days)",
  reddit_points_7d: "Reddit points (7 days)",
  reddit_mentions_7d: "Reddit mentions (7 days)",
  bluesky_mentions_7d: "Bluesky mentions (7 days)",
  stackoverflow_questions_7d: "Stack Overflow questions (7 days)",
  producthunt_upvotes: "Product Hunt upvotes",
  docker_pulls_30d: "Docker Hub pulls",
  crates_downloads_90d: "crates.io downloads (90 days)",
  wikipedia_views_30d: "Wikipedia views (30 days)",
  discord_members: "Discord members",
  google_trends_score: "Google Trends",
  benchmark_score: "Public test results",
  arxiv_citations: "arXiv citations",
  news_mentions_30d: "News mentions (30 days)",
  mastodon_mentions_7d: "Mastodon mentions (7 days)",
  lmarena_votes: "Votes cast on LMArena",
  hf_derivative_models: "Models built on it",
  aa_cost_per_task: "Price",
  openrouter_price_blended: "Price",
  output_tokens_per_second: "Output speed",
};

const TEST_LABELS: Record<string, string> = {
  "aa-intelligence-index": "Artificial Analysis Index",
  "aa-coding-index": "Artificial Analysis Coding Index",
  "aa-math-index": "Artificial Analysis Math Index",
  "aa-lcr": "AA-LCR",
  lmarena: "LMArena",
  hle: "Humanity's Last Exam",
  "gpqa-diamond": "GPQA Diamond",
  scicode: "SciCode",
  ifbench: "IFBench",
  "tau-banking": "τ-Bench Banking",
  "tau2-bench-telecom": "τ²-Bench Telecom",
  "terminal-bench-2-1": "Terminal-Bench 2.1",
  "terminal-bench-hard": "Terminal-Bench Hard",
  "swe-bench-verified": "SWE-bench Verified",
  livecodebench: "LiveCodeBench",
  humaneval: "HumanEval",
  "mmlu-pro": "MMLU-Pro",
  mmmu: "MMMU",
  math: "MATH",
  "math-500": "MATH-500",
  "aime-2024": "AIME 2024",
  "aime-2025": "AIME 2025",
  "open-llm-leaderboard": "Open LLM Leaderboard",
};

const NO_SIGNALS: SignalSeries[] = [];

interface Props {
  slug: string;
  agent: AgentDetail;
  // null when the server couldn't fetch them; the panel then fetches
  // them itself rather than showing "no signals".
  signals: SignalSeries[] | null;
  initialBenchmarks: BenchmarkResult[] | null;
  initialBreakdown: ScoreBreakdown | null;
}

export function ScoreBreakdownPanel({
  slug,
  agent,
  signals: initialSignals,
  initialBenchmarks,
  initialBreakdown,
}: Props) {
  const [window, setWindow] = useState<Window>("all");
  // Multi-open accordion: opening one pillar leaves any others
  // already open in place. One starts open so the first read shows
  // real numbers: test results for a model, use for an agent.
  const [expanded, setExpanded] = useState<Set<string>>(
    () => new Set([agent.entity_kind === "foundation_model" ? "quality" : "adoption"]),
  );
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

  // Every metric's score out of 100 and how much it counts, saved by the
  // scorer. Nothing is re-derived here: a second copy of the formulas
  // drifted from the first.
  const breakdownQuery = useQuery({
    queryKey: ["agent-breakdown", slug],
    queryFn: () => api.agentBreakdown(slug),
    initialData: initialBreakdown ?? undefined,
    staleTime: 5 * 60_000,
  });
  const breakdown = breakdownQuery.data;

  // The separate test results behind Quality.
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
  const tests = (benchmarks ?? [])
    .filter((b) => b.percentile != null)
    .sort((a, b) => b.percentile! - a.percentile!);

  // Each metric's readings over time, oldest first, for its sparkline.
  const history30d = useMemo(
    () =>
      new Map(
        signals.map((s) => [
          s.source,
          [...(s.points ?? [])]
            .sort((a, b) => Date.parse(a.captured_at) - Date.parse(b.captured_at))
            .map((p) => p.value),
        ]),
      ),
    [signals],
  );

  const pillars = PILLARS.filter((k) => isModel || k !== "efficiency").map((key) => ({
    key,
    score: agent.score?.[key],
    delta24h: pillarDelta(key),
    working: breakdown?.[key],
  }));

  return (
    <section className="rounded-md border border-border bg-card">
      <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
        <div>
          <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
            Score breakdown
          </div>
          <div className="text-[11px] text-muted-foreground">
            Everything is out of 100. Open a row to see what went into it.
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
          How it was worked out
        </div>
        <ul className="divide-y divide-border">
          {pillars.map((p) => {
            const open = expanded.has(p.key);
            const count =
              p.key === "quality" && isModel
                ? plural(tests.length, "test")
                : plural(p.working?.metrics.length ?? 0, "metric");
            return (
              <li key={p.key}>
                <button
                  type="button"
                  onClick={() => toggleExpanded(p.key)}
                  aria-expanded={open}
                  className="flex w-full items-center gap-2 px-3 py-2.5 text-left hover:bg-subtle/50 sm:gap-3 sm:px-4"
                >
                  <ChevronRight
                    className={cn(
                      "h-3.5 w-3.5 shrink-0 text-muted-foreground transition-transform",
                      open && "rotate-90",
                    )}
                  />
                  <span className="w-20 shrink-0 font-mono text-[11px] uppercase tracking-wider text-muted-foreground sm:w-24">
                    {p.key}
                  </span>
                  <span className="w-20 shrink-0">
                    {p.score == null ? (
                      <span className="text-base font-semibold">Unrated</span>
                    ) : (
                      <OutOf100 value={p.score} className="text-base" />
                    )}
                  </span>
                  <span className="hidden text-[11px] text-muted-foreground sm:inline">
                    {p.working && p.score != null ? `from ${count}` : ""}
                  </span>
                  {p.delta24h != null && Math.abs(p.delta24h) >= 0.005 && (
                    <span
                      className={cn(
                        "ml-auto shrink-0 font-mono text-xs",
                        p.delta24h > 0 ? "text-gain" : "text-loss",
                      )}
                    >
                      {p.delta24h > 0 ? "+" : ""}
                      {p.delta24h.toFixed(2)}{" "}
                      <span className="hidden sm:inline">in 24h</span>
                    </span>
                  )}
                </button>
                {open && (
                  <div className="space-y-3 border-t border-border bg-subtle/30 px-4 py-3 text-sm">
                    <p className="text-muted-foreground">
                      {EXPLAIN[p.key][isModel ? "model" : "agent"]}
                    </p>
                    {breakdownQuery.isError && !p.working ? (
                      <LoadError
                        onRetry={() => void breakdownQuery.refetch()}
                        retrying={breakdownQuery.isFetching}
                      />
                    ) : p.working ? (
                      <Working
                        pillar={p.key}
                        working={p.working}
                        tests={tests}
                        isModel={isModel}
                        history30d={history30d}
                      />
                    ) : (
                      <p className="text-muted-foreground">
                        {breakdownQuery.isLoading
                          ? "Loading…"
                          : p.score == null
                            ? "No data yet. Counts as 0.75 × the typical score."
                            : "Details appear after the next hourly update."}
                      </p>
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

// ----------------------------------------------------------- the working

function Working({
  pillar,
  working,
  tests,
  isModel,
  history30d,
}: {
  pillar: PillarKey;
  working: ScoreBreakdown[string];
  tests: BenchmarkResult[];
  isModel: boolean;
  history30d: Map<string, number[]>;
}) {
  // For a model, Quality is its tests: show those, not their average.
  const asTests = pillar === "quality" && isModel && tests.length > 0;
  // One index of many tests is enough alone; otherwise three are needed.
  const unfilled = tests.some((t) => t.benchmark_name === "aa-intelligence-index")
    ? 0
    : Math.max(0, 3 - tests.length);
  return (
    <>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {asTests
          ? tests.map((t) => (
              <MetricCard
                key={t.benchmark_id}
                label={TEST_LABELS[t.benchmark_name] ?? t.benchmark_name}
                score={t.percentile!}
                fact={`Scored ${formatResult(t.score)}, ${place(t)}`}
              />
            ))
          : working.metrics.map((m) => (
              <MetricCard
                key={m.source}
                label={SOURCE_LABELS[m.source] ?? m.source}
                score={m.score}
                fact={
                  m.source === "benchmark_score" ? plural(tests.length, "test") : factFor(m, pillar)
                }
                weight={m.share > 0 ? `counts for ${Math.round(m.share * 100)}%` : "not counted"}
                history={history30d.get(m.source)}
              />
            ))}
      </div>
      {asTests && unfilled > 0 && (
        <p className="text-muted-foreground">
          {plural(unfilled, "missing test")} counted as 50.
        </p>
      )}
      {working.capped_at != null && (
        <p className="text-muted-foreground">Can&apos;t be higher than Quality.</p>
      )}
      {working.typical != null && (
        <p className="text-muted-foreground">
          Closed source, so parts we can&apos;t measure count as typical.
        </p>
      )}
      {working.missing.length > 0 && !asTests && (
        <p className="text-[11px] text-muted-foreground">
          No data: {[...new Set(working.missing.map((s) => SOURCE_LABELS[s] ?? s))].join(", ")}
        </p>
      )}
    </>
  );
}

function MetricCard({
  label,
  score,
  fact,
  weight,
  history,
}: {
  label: string;
  score: number;
  fact: string;
  weight?: string;
  history?: number[];
}) {
  return (
    <div className="rounded-sm border border-border bg-card px-3 py-2">
      <div className="flex items-baseline justify-between gap-3">
        <span className="text-foreground/85">{label}</span>
        <OutOf100 value={score} className="shrink-0" />
      </div>
      <div className="mt-1 flex justify-between gap-3 text-xs text-muted-foreground">
        <span>{fact}</span>
        {weight && <span className="shrink-0">{weight}</span>}
      </div>
      {history && history.length > 1 && (
        <Sparkline
          values={history}
          width={220}
          height={28}
          className="mt-1.5 w-full"
          strokeWidth={1.25}
        />
      )}
    </div>
  );
}

function OutOf100({ value, className }: { value: number; className?: string }) {
  return (
    <span className={cn("num font-semibold", className)}>
      {value.toFixed(1)}
      <span className="text-[10px] font-normal text-muted-foreground">/100</span>
    </span>
  );
}

// ----------------------------------------------------------- helpers

/** What was measured, in words: "193 now, 28 a week ago". */
function factFor(m: MetricScore, pillar: PillarKey): string {
  if (m.raw == null) return "";
  if (pillar === "momentum") {
    return m.before == null
      ? `${formatCount(m.raw)} now, new this week`
      : `${formatCount(m.raw)} now, ${formatCount(m.before)} a week ago`;
  }
  switch (m.source) {
    case "aa_cost_per_task":
      return `$${formatResult(m.raw)} per task`;
    case "openrouter_price_blended":
      return `$${formatResult(m.raw)} per million tokens`;
    case "output_tokens_per_second":
      return `${Math.round(m.raw)} tokens a second`;
    case "github_first_response_hours_30d":
      return plural(Number(m.raw.toFixed(1)), "hour");
    case "github_issue_close_rate_30d":
      return `${Math.round(m.raw)} per 100 opened`;
    case "mcp_registry_listed":
      return "Listed";
    case "openrouter_token_volume_30d":
    case "openrouter_app_tokens_30d":
      return `${formatCount(m.raw)} tokens`;
    default:
      return formatCount(m.raw);
  }
}

/** "13th of 219" */
function place(t: BenchmarkResult): string {
  return `${ordinal(t.position!)} of ${t.tested}`;
}

function ordinal(n: number): string {
  const suffix =
    n % 100 >= 11 && n % 100 <= 13 ? "th" : (["th", "st", "nd", "rd"][n % 10] ?? "th");
  return `${n}${suffix}`;
}

function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

/** Up to two decimals, without trailing zeros: 51, 1509, 3.72. */
function formatResult(n: number): string {
  return String(n >= 1000 ? Math.round(n) : Number(n.toFixed(2)));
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
