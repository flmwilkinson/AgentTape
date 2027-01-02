import Link from "next/link";
import { notFound } from "next/navigation";
import type { Metadata } from "next";
import { api, ApiError } from "@/lib/api-client";
import { scoresAsOf } from "@/lib/as-of";
import { formatScore, relativeTime } from "@/lib/format";
import { INDEX_SUMMARIES } from "@/lib/index-summaries";
import { BackLink } from "@/components/back-link";
import { CompareTrayToggle } from "@/components/compare-tray";
import { IndexHistoryChart } from "@/components/index-history-chart";
import { MobileRankList, type MobileRankItem } from "@/components/mobile-rank-list";
import { MoverChip } from "@/components/mover-chip";
import { RankArrow } from "@/components/rank-arrow";
import { ScoringChangeNote } from "@/components/scoring-change-note";
import { scoringChangesIn } from "@/lib/scoring-change";
import { WatchToggle } from "@/components/watch-toggle";
import { WideOnly } from "@/components/wide-only";

// Cached; see app/agents/[slug]. Cached HTML keeps serving when the backend is slow or
// unreachable.
export const revalidate = 1800;

const SITE = process.env.NEXT_PUBLIC_SITE_URL ?? "https://agenttape.com";

// Render on first visit, then ISR-cache (same reasoning as
// agents/[slug]). These used to be pre-built at deploy, but the page
// rethrows on API timeouts (by design, so ISR keeps the last good
// copy), and at build time there is no good copy: one slow response
// during the build's burst of API calls failed the whole deploy.
// Only the first hit per index after a deploy pays for an SSR.
export async function generateStaticParams() {
  return [];
}

export async function generateMetadata({
  params,
}: {
  params: Promise<{ slug: string }>;
}): Promise<Metadata> {
  const { slug } = await params;
  try {
    const i = await api.getIndex(slug);
    return {
      title: i.name,
      description: `${i.name}: live index of ${i.members_count} AI agents, with constituents, weights and 30-day history. Updated from public signals.`,
      alternates: { canonical: `/indexes/${i.slug}` },
      openGraph: {
        title: `${i.name} — AgentTape`,
        images: [{ url: `/api/og/index/${i.slug}` }],
      },
    };
  } catch {
    // Metadata fetch failure shouldn't poison ISR — fall back to the
    // slug as the page title and let the page-level handler decide
    // 404 vs error vs cached-good-page.
    return { title: slug };
  }
}

export default async function IndexDetailPage({
  params,
}: {
  params: Promise<{ slug: string }>;
}) {
  const { slug } = await params;
  // Only call notFound() on a genuine 404 from the API. Timeouts,
  // 5xx, and network errors get re-thrown so Next.js's error
  // boundary (or the existing ISR cached page) handles them — and,
  // critically, ISR doesn't cache the resulting "not found" state
  // for 5 minutes when the API was just slow.
  let detail;
  try {
    detail = await api.getIndex(slug);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) {
      notFound();
    }
    throw e;
  }
  const [history, rebalances, asOf] = await Promise.all([
    api.indexHistory(slug, "30d").catch(() => []),
    api.indexRebalances(slug, 6).catch(() => []),
    scoresAsOf(),
  ]);

  const composite = detail.composite_value;
  const first = history[0]?.composite_value ?? null;
  // A 30-day move that spans a scoring change is the formula, not the market.
  const delta =
    composite != null && first != null && scoringChangesIn("30d").length === 0
      ? composite - first
      : null;

  const jsonLd = {
    "@context": "https://schema.org",
    "@type": "Dataset",
    name: detail.name,
    description: detail.methodology_md ?? `${detail.name} index`,
    identifier: detail.slug,
    url: `${SITE}/indexes/${detail.slug}`,
    dateModified: asOf ?? undefined,
    creator: { "@type": "Organization", name: "AgentTape", url: SITE },
  };

  return (
    <article>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }}
      />
      <div className="border-b border-border bg-card">
        <div className="container py-10">
          <BackLink href="/indexes" label="All indexes" className="mb-4" />
          <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
            Index
          </div>
          <h1 className="editorial mt-2 text-3xl font-semibold leading-tight md:text-5xl">
            {detail.name}
            {INDEX_SUMMARIES[detail.slug] && (
              <span className="font-normal text-muted-foreground">
                {": "}
                {INDEX_SUMMARIES[detail.slug]}
              </span>
            )}
          </h1>
          <p className="mt-2 text-xs text-muted-foreground">
            <a href="#rebalance-log" className="text-primary hover:underline">
              Rebalance log
            </a>{" "}
            · <a href="#methodology" className="text-primary hover:underline">Methodology</a>
          </p>
          <div className="mt-6 grid gap-6 md:grid-cols-[auto_1fr]">
            <div>
              <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
                Composite
              </div>
              <div className="mt-1 text-stat-xl font-semibold num">
                {formatScore(composite)}
              </div>
              {delta !== null && (
                <div className="mt-1">
                  <MoverChip delta={delta} unit="score" />
                  <span className="ml-2 text-xs text-muted-foreground">vs 30d ago</span>
                </div>
              )}
            </div>
            <div className="min-w-0">
              <IndexHistoryChart history={history} />
              <ScoringChangeNote window="30d" className="mt-2" />
            </div>
          </div>
        </div>
      </div>

      <div className="container py-8 md:py-12 space-y-12">
        {/* Constituents */}
        <section>
          <SectionHead label="Constituents" hint={`${detail.members_count} agents`} />
          <MobileRankList
            items={detail.constituents.map<MobileRankItem>((c, i) => ({
              slug: c.agent.slug,
              name: c.agent.name,
              label: `weight ${(c.weight * 100).toFixed(2)}%`,
              rank: c.agent.score?.rank_now ?? i + 1,
              score: c.agent.score?.agent_score ?? null,
              delta24h: c.agent.score?.delta_24h ?? null,
              rankDelta24h: c.agent.score?.rank_delta_24h ?? null,
            }))}
          />
          <WideOnly>
            <table className="num w-full min-w-[640px] text-sm">
              <thead className="text-xs uppercase tracking-wider text-muted-foreground">
                <tr className="border-b border-border">
                  <th className="px-3 py-2 text-right">Rank</th>
                  <th className="px-3 py-2 text-left">Agent</th>
                  <th className="px-3 py-2 text-right">24h</th>
                  <th className="px-3 py-2 text-right">Score</th>
                  <th className="px-3 py-2 text-right">Δ24h</th>
                  <th className="px-3 py-2 text-right hidden md:table-cell">Weight</th>
                  <th className="px-3 py-2 text-right hidden md:table-cell">Added</th>
                  <th className="px-3 py-2 text-center w-12">Cmp</th>
                  <th className="px-3 py-2 text-center w-12">Watch</th>
                </tr>
              </thead>
              <tbody>
                {detail.constituents.length === 0 && (
                  <tr>
                    <td
                      colSpan={9}
                      className="px-4 py-6 text-center text-xs text-muted-foreground"
                    >
                      No agents in this index yet — index hasn't rebalanced.
                    </td>
                  </tr>
                )}
                {detail.constituents.map((c, i) => (
                  <tr
                    key={c.agent.slug}
                    className="border-b border-border last:border-b-0"
                  >
                    <td className="px-3 py-2 text-right font-mono text-muted-foreground">
                      #{c.agent.score?.rank_now ?? i + 1}
                    </td>
                    <td className="px-3 py-2">
                      <Link
                        href={`/agents/${c.agent.slug}`}
                        className="font-sans font-medium hover:text-primary"
                      >
                        {c.agent.name}
                      </Link>
                    </td>
                    <td className="px-3 py-2 text-right">
                      <RankArrow
                        delta={c.agent.score?.rank_delta_24h ?? null}
                        rankNow={c.agent.score?.rank_now ?? null}
                      />
                    </td>
                    <td className="px-3 py-2 text-right font-semibold">
                      {formatScore(c.agent.score?.agent_score ?? null)}
                    </td>
                    <td className="px-3 py-2 text-right">
                      {c.agent.score?.delta_24h != null ? (
                        <MoverChip
                          delta={c.agent.score.delta_24h}
                          unit="score"
                          variant="outline"
                        />
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right text-muted-foreground hidden md:table-cell">
                      {(c.weight * 100).toFixed(2)}%
                    </td>
                    <td className="px-3 py-2 text-right text-muted-foreground hidden md:table-cell">
                      {relativeTime(c.added_at)}
                    </td>
                    <td className="px-3 py-2 text-center">
                      <CompareTrayToggle slug={c.agent.slug} />
                    </td>
                    <td className="px-3 py-2 text-center">
                      <WatchToggle slug={c.agent.slug} size="sm" />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </WideOnly>
        </section>

        {/* Rebalance log */}
        <section id="rebalance-log" className="scroll-mt-16">
          <SectionHead label="Rebalance log" />
          <ol className="space-y-4">
            {rebalances.length === 0 && (
              <li className="text-xs text-muted-foreground">
                No rebalances yet.
              </li>
            )}
            {rebalances.map((r) => (
              <li
                key={r.id}
                className="rounded-md border border-border bg-card p-4 text-sm"
              >
                <div className="flex flex-wrap items-baseline gap-3">
                  <span className="font-mono text-[11px] uppercase tracking-wider text-muted-foreground">
                    {new Date(r.run_at).toLocaleString()}
                  </span>
                  <span className="text-muted-foreground">·</span>
                  <span className="num">
                    +{(r.additions?.length ?? 0)} added
                  </span>
                  <span className="num">−{(r.removals?.length ?? 0)} removed</span>
                  <span className="num text-muted-foreground">
                    ~{(r.weight_changes?.length ?? 0)} reweights
                  </span>
                </div>
                {r.narrative_md && (
                  <p className="editorial mt-3 max-w-prose text-base leading-relaxed text-foreground/90">
                    {r.narrative_md}
                  </p>
                )}
              </li>
            ))}
          </ol>
        </section>

        {/* Methodology */}
        {detail.methodology_md && (
          <section id="methodology" className="scroll-mt-16">
            <SectionHead label="Methodology" />
            <div className="rounded-md border border-border bg-editorial p-6 md:p-8">
              <pre className="editorial whitespace-pre-wrap font-serif text-base leading-relaxed text-foreground/90">
                {detail.methodology_md}
              </pre>
            </div>
          </section>
        )}
      </div>
    </article>
  );
}

function SectionHead({ label, hint }: { label: string; hint?: string }) {
  return (
    <div className="mb-3">
      <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
        {label}
      </div>
      {hint && <div className="text-xs text-muted-foreground">{hint}</div>}
    </div>
  );
}
