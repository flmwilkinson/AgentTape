import { execSync } from "node:child_process";
import path from "node:path";
import Link from "next/link";

export const metadata = {
  title: "Methodology",
  description:
    "How AgentTape discovers, scores, and indexes AI agents and foundation models — the pillars, the weights, the formulas.",
};

// Resolve the methodology page's last commit timestamp at build time.
// `git log -1 --format=%cI` gives an ISO-8601 string. We try git
// because file mtime on Vercel is the build time, not the meaningful
// "when was this rule last changed" answer.
function lastRevisedISO(): string | null {
  try {
    const here = path.dirname(__filename);
    const stdout = execSync('git log -1 --format=%cI -- "page.tsx"', {
      cwd: here,
      encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
    }).trim();
    return stdout || null;
  } catch {
    return null;
  }
}

const LAST_REVISED = lastRevisedISO();

// Per-pillar story content. Co-located here so the rendered prose
// stays in lock-step with the source lists. Each entry says what
// question the pillar answers, then names the signals that feed it
// for each entity kind.
interface PillarStory {
  pillar: string;
  question: string;
  app_intro: string;
  app_signals: string[];
  fm_intro: string;
  fm_signals: string[];
}

// Signal lists below are alphabetical within each pillar to keep
// the visual scan consistent across FM and App. Source of truth for
// the actual scoring is ``apps/scoring/compute.py:PILLAR_SOURCES_*``.
const PILLARS: PillarStory[] = [
  {
    pillar: "Adoption",
    question: "Is anyone actually using this?",
    app_intro:
      "Scored in four groups: installs 0.45 (the best of PyPI, npm, crates.io, Docker and Hugging Face, plus 10% of each other channel, so a second registry never lowers the score), GitHub stars 0.20, talk 0.25 (GitHub mentions, tech news, Stack Overflow, Product Hunt) and an MCP registry listing 0.10. A group with no readings drops out and the others are rescaled.",
    app_signals: [
      "Crates.io downloads (90d)",
      "Docker pulls (all time)",
      "GitHub mentions (7d)",
      "GitHub stars",
      "HF downloads (30d)",
      "MCP registry listed (counts only when listed)",
      "npm weekly",
      "Product Hunt upvotes",
      "PyPI monthly",
      "Stack Overflow questions (7d)",
      "Tech-news mentions (30d)",
    ],
    fm_intro:
      "Weighted by how directly each signal measures use: OpenRouter token volume 0.40 (the closest public proxy for real billable usage), GitHub repos using the model 0.25, Hugging Face downloads 0.15, and talk 0.20 (Hacker News, Bluesky, GitHub mentions, tech news and stars, averaged). A group with no readings drops out and the others are rescaled, so a closed model is scored on tokens, repos and talk.",
    fm_signals: [
      "Bluesky mentions (7d)",
      "GitHub mentions (7d)",
      "GitHub repos using model",
      "GitHub stars",
      "HF downloads (30d)",
      "HN mentions (7d)",
      "OpenRouter token volume (30d)",
      "Tech-news mentions (30d)",
    ],
  },
  {
    pillar: "Quality",
    question: "How capable is this on the work that matters?",
    app_intro:
      "Two parts: published benchmark performance plus maintainer responsiveness. The benchmark side is genuinely sparse for most application agents — we match where the tool appears in agentic-coding leaderboards (SWE-bench Verified harness entries like \"mini-SWE-agent + Claude Opus 4.7\" land on the harness), in the Galileo + HAL agent leaderboards, or in any benchmark we scrape that names the tool directly. Most tools have no published benchmark and rely entirely on the responsiveness signals.",
    app_signals: [
      "Benchmark score (mean of normalised results from agentic-coding leaderboards)",
      "GitHub first-response hours (30d, inverted)",
      "GitHub issue close rate (30d)",
    ],
    fm_intro:
      "Mean percentile rank across the canonical FM benchmark suite (SWE-bench Verified, GPQA Diamond, MMLU-Pro, AIME, MMMU, Terminal-Bench Hard, HLE, SciCode, IFBench, lmarena, Open LLM, etc.). Percentile rank is coverage-robust: what matters is consistently beating peers on the benchmarks tested, not the absolute number on a longer-or-shorter list. Three benchmarks are the full measure. A model on one or two counts each missing benchmark at the 50th percentile, so a brand-new flagship that tops its first leaderboard gets partial credit (about 67) instead of reading as unmeasured, and can't outrank a model proven across three or more.",
    fm_signals: [
      "Benchmark percentile rank across the FM benchmark suite",
      "Sources: Artificial Analysis API · lmarena-ai HF dataset · Open LLM Leaderboard · SWE-bench · TIGER-Lab MMLU-Pro",
    ],
  },
  {
    pillar: "Momentum",
    question: "Is interest in this growing or fading?",
    app_intro:
      "Rate of change on the adoption signals plus release cadence, Google Trends, and academic mindshare via arXiv citation velocity. Flat usage = score 50, doubling = 100, halving = 0.",
    app_signals: [
      "arXiv citations (7-day ROC)",
      "Bluesky mentions (7-day ROC)",
      "GitHub releases (90d)",
      "GitHub stars (7-day ROC)",
      "Google Trends",
      "HF downloads (7-day ROC)",
      "HN mentions (7-day ROC)",
      "npm weekly (7-day ROC)",
      "PyPI monthly (7-day ROC)",
    ],
    fm_intro:
      "Same rate-of-change treatment applied to FM-shaped signals, with OpenRouter token volume as the production-traffic rate.",
    fm_signals: [
      "Bluesky mentions (7-day ROC)",
      "GitHub mentions (7-day ROC)",
      "Google Trends",
      "HF downloads (7-day ROC)",
      "HN mentions (7-day ROC)",
      "OpenRouter tokens (7-day ROC)",
    ],
  },
  {
    pillar: "Community",
    question: "Who's engaging beyond just using it?",
    app_intro:
      "Contributors, forks, points and likes — signals of investment, not just consumption. An app with 1k contributors is structurally different from one with 1k downloads.",
    app_signals: [
      "Bluesky mentions (7d)",
      "Discord members",
      "GitHub contributors",
      "GitHub forks",
      "HF likes",
      "HN points (7d)",
    ],
    fm_intro:
      "Two halves. Voters: how many blind head-to-head votes people have cast for the model on LMArena, summed over its reasoning-effort entries. This covers closed models, which have nothing to fork. Builders: for open-weight models, how many fine-tunes, adapters, quantizations and merges people have published on its Hugging Face repo, plus the repo's likes. A closed model has no repo, so its votes carry the pillar.",
    fm_signals: [
      "LMArena votes (overall category)",
      "Hugging Face derivative models (open weights)",
      "HF likes (open weights)",
      "GitHub contributors (open weights, where a repo is linked)",
    ],
  },
  {
    pillar: "Efficiency",
    question: "How practical is this to ship in production?",
    app_intro:
      "Not used for applications — apps run on the user's hardware and their cost/speed depends on the model they're configured with, not the tool itself.",
    app_signals: ["— (Application entity kind has no Efficiency pillar)"],
    fm_intro:
      "Value for money: what the model costs next to the cheapest model that is at least as good. Price is compared with the cheapest model whose Quality is equal or better (within 2 points), not with a fixed dollar figure, so paying for the best model isn't penalised and paying ten times the price of an equally good model is. Price is cost per task where Artificial Analysis measures it (the dollars to run one Intelligence Index task, reasoning tokens included), because a model that is cheap per token but thinks for ten times as long costs more per answer. Otherwise it is the per-token price from OpenRouter, blended 7 parts cached input, 2 parts input, 1 part output, as agent workloads use. Value is 70% of the pillar and output speed 30%. A model with no price is Unrated here, and one with no benchmarks counts as only as good as the fill, so a low price alone can't top the pillar.",
    fm_signals: [
      "Cost per Intelligence Index task (Artificial Analysis), against the cheapest equal-or-better model",
      "Else blended $/M tokens (7 cached input : 2 input : 1 output, OpenRouter), the same way",
      "Output tokens/sec (Artificial Analysis)",
    ],
  },
];


export default function MethodologyPage() {
  return (
    <article className="container py-12 md:py-20 max-w-3xl">
      <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
        Methodology
      </div>
      <h1 className="editorial mt-3 text-4xl font-semibold leading-[1.05] md:text-6xl">
        How AgentTape works.
      </h1>
      <p className="editorial mt-6 text-xl leading-relaxed text-muted-foreground md:text-2xl">
        The index is autonomously populated by software that watches the
        AI ecosystem and admits things on the day they start to matter.
        No curated seed list. Every input published.
      </p>
      <p className="mt-4 text-sm text-muted-foreground">
        Every change to scoring, weights, or index rules ships as a commit —
        see the{" "}
        <Link
          href="/methodology/changelog"
          className="text-primary hover:underline"
        >
          methodology changelog
        </Link>
        .
      </p>

      <nav
        aria-label="Methodology contents"
        className="mt-10 rounded-md border border-border bg-card p-4"
      >
        <div className="mb-2 font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
          Contents
        </div>
        <ol className="grid grid-cols-1 gap-1 text-sm sm:grid-cols-2">
          {[
            ["1", "Discovery", "discovery"],
            ["2", "Refresh tiers", "refresh-tiers"],
            ["3", "The AgentScore", "score"],
            ["4", "The pillars", "pillars"],
            ["5", "Scoring formulas", "formulas"],
            ["6", "Why some agents are Unrated", "unrated"],
            ["7", "Manipulation resistance", "manipulation"],
            ["8", "Indexes", "indexes"],
            ["9", "Show your work", "show-your-work"],
          ].map(([num, label, anchor]) => (
            <li key={anchor} className="font-mono text-foreground/80">
              <a href={`#${anchor}`} className="hover:text-primary">
                <span className="text-muted-foreground">{num}.</span>{" "}
                <span className="font-sans">{label}</span>
              </a>
            </li>
          ))}
        </ol>
      </nav>

      <section className="prose prose-zinc mt-12 max-w-none editorial space-y-5 text-base leading-relaxed text-foreground/90 md:text-lg">
        {/* ---------- 1. Discovery ---------- */}
        <H2 id="discovery">1. Discovery — how agents enter the index</H2>
        <p>
          Nothing on AgentTape was added by hand. A discovery service
          sweeps a fixed list of public sources on its own schedule and
          opens a candidate row for anything matching an AI-agent or
          foundation-model pattern. A second pass scores each candidate
          and either admits it, rejects it, or leaves it pending for
          weekly review.
        </p>
        <p>
          <strong>Sources swept:</strong> GitHub search (repos matching
          agent-frame patterns), Hugging Face trending, OpenRouter
          models catalogue (every published foundation model), MCP
          registries, npm and PyPI, arXiv, and the Hacker News
          firehose. Each source ingests on its own cadence — none of
          them gate on the others.
        </p>
        <p>
          Promotion scores each candidate on five axes: LLM dependency,
          agent-vocabulary match, popularity floor, maintenance, and
          packaged distribution. Four small substance bonuses (each
          capped at 0.05) tip borderline cases — declared topics,
          description length, multi-ecosystem packaging, recent commit
          activity. Archived or disabled GitHub repos are
          hard-rejected.
        </p>

        {/* ---------- 2. Refresh tiers ---------- */}
        <H2 id="refresh-tiers">2. Refresh tiers — how often signals update</H2>
        <p>
          Signals refresh on two cadences. The split balances ticker
          freshness against upstream rate limits — anything hitting a
          benchmark site or a slow JSON API runs once a day; everything
          else runs hourly.
        </p>
        <div className="overflow-x-auto rounded-md border border-border bg-card">
          <table className="num w-full text-sm [&_td]:break-words [&_th]:break-words">
            <thead>
              <tr className="border-b border-border text-xs uppercase tracking-wider text-muted-foreground">
                <th className="px-3 py-2 text-left font-medium">Tier</th>
                <th className="px-3 py-2 text-left font-medium">Cadence</th>
                <th className="px-3 py-2 text-left font-medium">What runs</th>
              </tr>
            </thead>
            <tbody>
              <tr className="border-b border-border align-top">
                <td className="px-3 py-2 font-medium">Fast</td>
                <td className="px-3 py-2 text-muted-foreground">~1 hour</td>
                <td className="px-3 py-2 text-muted-foreground">
                  arXiv citations · Bluesky / HN
                  mentions · Crates.io downloads · Docker pulls · GitHub
                  stars, forks, contributors, commits, mentions · HF
                  downloads, likes, trending rank · MCP registry · npm
                  weekly · Product Hunt · PyPI monthly · Stack Overflow questions · OpenRouter prices. Drives the live ticker; inserts are
                  deduped per signal so only changed values write.
                </td>
              </tr>
              <tr className="align-top">
                <td className="px-3 py-2 font-medium">Slow</td>
                <td className="px-3 py-2 text-muted-foreground">daily</td>
                <td className="px-3 py-2 text-muted-foreground">
                  Artificial Analysis API (10+ canonical FM benchmarks,
                  cost, speed) · FM leaderboards (lmarena, SWE-bench,
                  MMLU-Pro, Open LLM) · llm-stats per-benchmark pages ·
                  Discord members · GitHub releases (90d) · GitHub
                  issue close-rate · GitHub first-response hours ·
                  GitHub repos using model · Google Trends · OpenRouter token volume (per-model pages) · Tech-news mentions (GDELT).
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        {/* ---------- 3. The AgentScore ---------- */}
        <H2 id="score">3. The AgentScore</H2>
        <p>
          One number, 0-100, computed as a weighted sum of pillar
          scores. Applications have four pillars; foundation models
          have five (Efficiency adds cost + speed, which doesn't apply
          to apps that run on user hardware).
        </p>
        <p>
          Weights differ by entity kind because the question "what
          makes a coding tool good" is not the question "what makes a
          foundation model good". A 70 for an app and a 70 for an FM
          are not directly comparable — use the per-kind boards (
          <Link href="/models" className="text-primary hover:underline">Models</Link>,{" "}
          <Link href="/sectors" className="text-primary hover:underline">Sectors</Link>)
          when you want a fair comparison.
        </p>
        <div className="grid gap-4 md:grid-cols-2">
          <div className="rounded-md border border-border bg-card p-4">
            <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
              Application — 4 pillars
            </div>
            <ul className="mt-2 space-y-0.5 text-sm">
              <li><span className="font-mono num">0.40</span> <strong>Adoption</strong></li>
              <li><span className="font-mono num">0.20</span> <strong>Quality</strong></li>
              <li><span className="font-mono num">0.10</span> <strong>Momentum</strong></li>
              <li><span className="font-mono num">0.30</span> <strong>Community</strong></li>
            </ul>
          </div>
          <div className="rounded-md border border-border bg-card p-4">
            <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
              Foundation model — 5 pillars
            </div>
            <ul className="mt-2 space-y-0.5 text-sm">
              <li><span className="font-mono num">0.45</span> <strong>Quality</strong></li>
              <li><span className="font-mono num">0.20</span> <strong>Adoption</strong></li>
              <li><span className="font-mono num">0.15</span> <strong>Community</strong></li>
              <li><span className="font-mono num">0.10</span> <strong>Efficiency</strong></li>
              <li><span className="font-mono num">0.10</span> <strong>Momentum</strong></li>
            </ul>
          </div>
        </div>
        <p>
          A pillar with no signals counts at 0.75 times the median of
          that pillar for the agent's kind. Unmeasured is treated as
          somewhat below typical: not as zero, which made the headline
          partly a measure of how much data we hold, and not as average,
          which would reward gaps. A pillar measured at the median still
          beats an unmeasured one. Coverage, the share of the weight
          resting on measured pillars, sits alongside every score: a
          foundation model rated on everything except Quality has 55% coverage.
          The Models board lets you click any column header to re-sort
          by that single pillar.
        </p>

        {/* ---------- 4. The pillars ---------- */}
        <H2 id="pillars">4. The pillars</H2>
        <p>
          What each pillar answers, and the signals that drive it for
          each entity kind. The lists below mirror{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-sm">
            PILLAR_SOURCES
          </code>{" "}
          in{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-sm">
            apps/scoring/compute.py
          </code>
          , which is what the scorer actually uses.
        </p>
        {PILLARS.map((p) => (
          <div
            key={p.pillar}
            className="rounded-md border border-border bg-card p-5"
          >
            <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
              {p.pillar}
            </div>
            <p className="mt-1 editorial text-lg font-medium text-foreground">
              {p.question}
            </p>
            <div className="mt-4 grid gap-5 md:grid-cols-2">
              <div>
                <div className="mb-1 text-xs uppercase tracking-wider text-muted-foreground">
                  Application
                </div>
                <p className="text-sm text-muted-foreground">{p.app_intro}</p>
                <ul className="mt-2 space-y-0.5 text-xs text-foreground/85">
                  {p.app_signals.map((src) => (
                    <li key={src} className="font-mono">
                      {src}
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <div className="mb-1 text-xs uppercase tracking-wider text-muted-foreground">
                  Foundation model
                </div>
                <p className="text-sm text-muted-foreground">{p.fm_intro}</p>
                <ul className="mt-2 space-y-0.5 text-xs text-foreground/85">
                  {p.fm_signals.map((src) => (
                    <li key={src} className="font-mono">
                      {src}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          </div>
        ))}

        {/* ---------- 5. Scoring formulas ---------- */}
        <H2 id="formulas">5. Scoring formulas</H2>
        <p>
          Four families of formula, applied per signal kind. Each
          produces a 0-100 contribution; the pillar score is the
          arithmetic mean of available contributions, except Adoption,
          which is a weighted mean of signal groups (see the pillar
          cards above).
        </p>
        <H3>Counts (most signals)</H3>
        <pre className="rounded-md border border-border bg-card p-4 font-mono text-sm leading-relaxed">
{`scaled(v, anchor) = min(100, 50 × log₁₀(v + 1) / log₁₀(anchor + 1))`}
        </pre>
        <p>
          A log curve so a project with 1,000 stars scores 50 and one
          with 100,000 stars doesn't get 100× the credit. Each anchor
          is the value at which the signal scores exactly 50 — chosen
          so the median agent in each population lands near the middle
          of the scale. Anchor table lives in source at{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-sm">
            apps/scoring/compute.py:ANCHORS
          </code>
          .
        </p>
        <H3>Benchmarks (Quality pillar)</H3>
        <p>
          Mean <strong>percentile rank</strong> across the agent's
          benchmark coverage. For each benchmark the agent has been
          scored on, its score is ranked against every other agent on
          that benchmark and converted to a 0-100 percentile. The
          pillar score is the mean of those percentiles.
        </p>
        <p>
          Percentile rank is coverage-robust: a model with 5
          benchmarks all at the 95th percentile beats a model with 10
          benchmarks averaging the 70th. It also stops easy benchmarks
          from inflating a score, because a high mark on a benchmark
          most models ace only earns a middling percentile. If two
          models were tested on the same benchmarks and A beats B on
          each, A ranks higher. When their benchmark lists differ, the
          extra benchmarks can still move the order either way. The
          previous formula (mean of normalised scores) let a model
          outrank a strictly better competitor just by having extra
          easy benchmarks pulling its mean up.
        </p>
        <p>
          Three distinct benchmarks are the full measure. Below that,
          each missing benchmark counts as the 50th percentile: a model
          whose only result is the top of LMArena scores (100 + 50 +
          50) / 3 ≈ 67. Until December 2026 such a model was Unrated on
          Quality, which with Quality the largest weight sank every
          brand-new flagship below hundreds of older models.
        </p>
        <p>
          Foundation-model weights changed at the same time. Quality
          went from 0.35 to 0.45 and Efficiency from 0.20 to 0.10,
          because price could cancel most of a frontier model&apos;s
          capability lead and the top of the board was mostly cheap
          mid-tier models. Community went from 0.10 to 0.15 once it had
          real data, and Adoption from 0.25 to 0.20.
        </p>
        <H3>Value (Efficiency pillar)</H3>
        <pre className="rounded-md border border-border bg-card p-4 font-mono text-sm leading-relaxed">
{`P*    = cheapest price among models with Quality ≥ Q − 2
value = clamp(100 + 50 × log₁₀(P* / P), 0, 100)
Efficiency = 0.7 × value + 0.3 × speed`}
        </pre>
        <p>
          P is the model&apos;s price and Q its Quality. A model on the
          price–quality frontier scores 100: nothing as good costs less.
          Paying 10× the cheapest equally good option scores 50; 100×
          scores 0. Only models with all three benchmarks measured, and
          a price, define the frontier, so a model with one lucky
          result can&apos;t mark the rest down. The board&apos;s
          &ldquo;Best value&rdquo; label is the same test on per-token
          price.
        </p>
        <p>
          Why relative, not a fixed price: the price of a given level of
          capability has been falling by between 9× and 900× a year,
          depending on the level (
          <a
            href="https://epoch.ai/data-insights/llm-inference-price-trends"
            className="text-primary hover:underline"
          >
            Epoch AI
          </a>
          ), so any fixed &ldquo;$5 per million tokens is average&rdquo;
          anchor goes stale within months. Why cost per task: the
          cheaper model per token is often not the cheaper model per
          answer, because models spend very different numbers of tokens
          on the same task, reasoning included (
          <a
            href="https://artificialanalysis.ai/methodology/intelligence-benchmarking"
            className="text-primary hover:underline"
          >
            Artificial Analysis
          </a>{" "}
          publishes the cost per task;{" "}
          <a
            href="https://arxiv.org/abs/2504.13359"
            className="text-primary hover:underline"
          >
            cost-of-pass
          </a>{" "}
          is the research version of the idea). Until December 2026
          Efficiency was a fixed $/M anchor plus speed, capped at
          Quality.
        </p>
        <H3>Momentum (7-day rate of change)</H3>
        <pre className="rounded-md border border-border bg-card p-4 font-mono text-sm leading-relaxed">
{`roc_7d     = (now − then) / max(then, 1)
scaled_roc = clamp(50 + 50 × roc_7d, 0, 100)`}
        </pre>
        <p>
          0% growth → 50, +100% → 100, −50% → 0. A signal first seen
          inside the 7-day window (no "then" reading) gets a 60 — a
          small "newly arrived" bias, not the punitive 0 a missing
          baseline would otherwise imply. A reading of zero contributes
          nothing: there is no momentum in no activity, and counting it
          used to hand every silent model a synthetic floor score.
        </p>
        <H3>Special cases</H3>
        <p>
          A handful of signals don't fit the count log-curve.{" "}
          <strong>MCP registry listed</strong> is binary (0 → 0, 1 →
          75 — a hand-picked credibility bonus).{" "}
          <strong>HF trending rank</strong> and{" "}
          <strong>GitHub first-response hours</strong> are inverted:
          lower input = higher score, with the same log shape mirrored.{" "}
          <strong>Price</strong> isn&apos;t anchored at all: it is scored
          against the price&ndash;quality frontier (see Value above).
        </p>

        {/* ---------- 6. Unrated ---------- */}
        <H2 id="unrated">6. Why some agents are Unrated</H2>
        <p>
          A pillar with no signals on file is Unrated rather than zero.
          The pillar's card on an agent page reads "Unrated" (no data).
          In the headline that pillar counts at 0.75 times the median
          for the agent's kind, as described under the weights above.
        </p>
        <p>
          Quality is Unrated only with no benchmark at all. One or two
          benchmarks give partial credit, with the missing ones counted
          as average, until more leaderboards pick the model up.
        </p>

        {/* ---------- 7. Manipulation ---------- */}
        <H2 id="manipulation">7. Manipulation resistance</H2>
        <p>
          Three patterns trigger automatic flags. Flagged signals are
          excluded from the score while the flag is live; the agent's
          record carries the reason. A flag is evidence for review, not
          a verdict: one that stops re-firing expires 14 days after it
          was last raised. The{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-sm">
            manipulation_resistance
          </code>{" "}
          confidence on every score envelope reflects how clean the
          inputs were.
        </p>
        <ul className="list-disc pl-6">
          <li>
            <strong>star_spike_no_contrib_diversity</strong> — a 10×
            star jump in 24 hours from very few distinct contributors.
            Excludes <code>github_stars</code> for that tick.
          </li>
          <li>
            <strong>hf_surge_no_github</strong> — a Hugging Face
            download surge with no accompanying GitHub activity.
            Excludes <code>hf_downloads_30d</code>.
          </li>
          <li>
            <strong>coordinated_hn_posting</strong> — a burst of HN
            mentions with low account-age diversity. Excludes{" "}
            <code>hn_mentions_7d</code> and <code>hn_points_7d</code>.
            Not applied to foundation models: a model launch has
            exactly this shape, and the rule was written for small
            app repos.
          </li>
        </ul>

        {/* ---------- 8. Indexes ---------- */}
        <H2 id="indexes">8. Indexes</H2>
        <p>
          Six indexes at launch — each with eligibility rules
          published in code, equal-weight v1, rebalanced Mondays at
          03:00 UTC. Every diff is logged with a short narrative.
        </p>
        <ul className="list-disc pl-6">
          <li><strong>TAPE-100</strong> — top 100 application agents. Foundation models have their own index, FM-50, because the two kinds' scores aren't comparable.</li>
          <li><strong>FM-50</strong> — top 50 foundation models.</li>
          <li>
            <strong>CODE-25</strong> — top 25 coding agents
            (capability:code-generation, application).
          </li>
          <li>
            <strong>WEB-25</strong> — top 25 browser agents
            (capability:browsing, application).
          </li>
          <li>
            <strong>OSS-50</strong> — top 50 open-source applications.
          </li>
          <li>
            <strong>MCP-25</strong> — top 25 MCP servers
            (deployment:mcp-server).
          </li>
        </ul>

        {/* ---------- 9. Show your work ---------- */}
        <H2 id="show-your-work">9. Show your work</H2>
        <p>
          Every agent page exposes its raw signals as a downloadable
          CSV. Every index page links its rebalance log. Methodology
          changes are versioned in the{" "}
          <a
            className="text-primary underline-offset-2 hover:underline"
            href="https://github.com/flmwilkinson/AgentTape"
          >
            repository
          </a>
          ; corrections welcome via{" "}
          <a
            href="https://github.com/flmwilkinson/AgentTape/issues"
            className="text-primary hover:underline"
          >
            Issues
          </a>{" "}
          or{" "}
          <a
            href="https://github.com/flmwilkinson/AgentTape/discussions"
            className="text-primary hover:underline"
          >
            Discussions
          </a>
          .
        </p>
      </section>

      <hr className="my-16 border-border" />
      <p className="text-xs text-muted-foreground">
        Last revised{" "}
        {LAST_REVISED ? (
          <time dateTime={LAST_REVISED}>
            {new Date(LAST_REVISED).toLocaleDateString("en-GB", {
              day: "numeric",
              month: "long",
              year: "numeric",
            })}
          </time>
        ) : (
          "on the most recent deploy"
        )}
        . Comments and corrections at{" "}
        <a
          href="https://github.com/flmwilkinson/AgentTape/issues"
          className="text-primary hover:underline"
        >
          github.com/flmwilkinson/AgentTape/issues
        </a>
        .
      </p>
    </article>
  );
}

function H2({
  id,
  children,
}: {
  id?: string;
  children: React.ReactNode;
}) {
  return (
    <h2
      id={id}
      className="editorial mt-12 scroll-mt-24 text-2xl font-semibold leading-snug text-foreground md:text-3xl"
    >
      {children}
    </h2>
  );
}

function H3({ children }: { children: React.ReactNode }) {
  return (
    <h3 className="editorial mt-8 text-xl font-semibold leading-snug text-foreground md:text-2xl">
      {children}
    </h3>
  );
}
