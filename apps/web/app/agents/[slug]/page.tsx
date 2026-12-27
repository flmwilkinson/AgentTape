import Link from "next/link";
import { notFound } from "next/navigation";
import { Download, ExternalLink, Github } from "lucide-react";
import type { Metadata } from "next";
import { api, ApiError } from "@/lib/api-client";
import { descriptionWithoutName, relativeTime } from "@/lib/format";
import { agentIsIndexable, variantBaseSlug } from "@/lib/indexable";
import { AgentBadgeSnippet } from "@/components/agent-badge-snippet";
import { AgentLiveHeader } from "@/components/agent-live-header";
import { BackLink } from "@/components/back-link";
import { FmFactsPanel } from "@/components/fm-facts-panel";
import { ScoreBreakdownPanel } from "@/components/score-breakdown-panel";
import { TickerCard } from "@/components/ticker-card";

// Cached for an hour. There are thousands of these pages and Vercel
// charges for each rebuild, so they refresh less often than the boards;
// the score in the header updates live once the page is open. The cached
// page keeps being served when the backend is slow or down.
export const revalidate = 3600;

const SITE = process.env.NEXT_PUBLIC_SITE_URL ?? "https://agenttape.com";

// Render every agent on first visit, then ISR-cache it for an hour.
// Deliberately NOT pre-rendering the top 50 at build: that fires
// ~250 API calls at once from the build workers, the API times out
// under the burst, and the page throws (by design, so ISR keeps the
// last good copy), which fails the whole deploy. Deploys shouldn't
// depend on the API being up. The empty array (rather than no
// generateStaticParams at all) is what keeps the route ISR-cacheable.
export async function generateStaticParams() {
  return [];
}

export async function generateMetadata(
  { params }: { params: Promise<{ slug: string }> },
): Promise<Metadata> {
  const { slug } = await params;
  try {
    const a = await api.getAgent(slug);
    const kind =
      a.entity_kind === "foundation_model" ? "foundation model" : "AI agent";
    // Build a real description even when the agent's own blurb is
    // empty: kind + score + the top capability tag is enough to
    // give Google something distinct to index per agent.
    const cap = a.tags.find((t) => t.kind === "capability");
    const capLabel = cap?.display_name ?? cap?.value;
    const score = a.score?.agent_score?.toFixed(1);
    const fallback =
      [
        `${a.name} is a${kind === "AI agent" ? "n" : ""} ${kind}`,
        capLabel ? `for ${capLabel.toLowerCase()}` : null,
        score ? `currently scoring ${score} on AgentTape's 0-100 AgentScore` : null,
      ]
        .filter(Boolean)
        .join(" ") + ". Live ranking, score breakdown and benchmarks.";
    // Search Console shows most visitors arrive searching for a repo by
    // name, often with "github", "repo" or the owner attached ("couch tv
    // github", "seagey couch tv"). Putting owner/repo and "GitHub" in
    // the title and snippet matches those queries and tells the
    // searcher this page is about the repo they want.
    const repo = a.github_repo;
    const title = repo
      ? `${a.name} (${repo}): GitHub stats and AgentScore`
      : `${a.name}: AgentScore, benchmarks and signals`;
    const factParts = [
      repo ? `GitHub: ${repo}` : null,
      score ? `AgentScore ${score}/100` : null,
    ].filter(Boolean);
    const facts = factParts.length ? `${factParts.join(" · ")}.` : "";
    // Keep at least 60 chars of the agent's own blurb even when the
    // repo name is long; Google trims overly long snippets itself.
    const blurb = descriptionWithoutName(a.name, a.description);
    const base = await mainModelOf(a);
    const description = blurb
      ? `${truncate(blurb, Math.max(60, 155 - facts.length))} ${facts}`.trim()
      : `${fallback}${repo ? ` GitHub: ${repo}.` : ""}`;
    return {
      title,
      description,
      alternates: { canonical: `/agents/${a.slug}` },
      openGraph: {
        title: `${a.name} | AgentTape`,
        description,
        url: `/agents/${a.slug}`,
        type: "website",
        images: [{ url: `/api/og/agent/${a.slug}`, width: 1200, height: 630 }],
      },
      twitter: {
        card: "summary_large_image",
        title: `${a.name} | AgentTape`,
        description,
        images: [`/api/og/agent/${a.slug}`],
      },
      // Too little data, or a duplicate of another model's page: keep
      // it out of search (see lib/indexable.ts).
      ...(agentIsIndexable(a, () => base !== null)
        ? {}
        : { robots: { index: false, follow: true } }),
    };
  } catch {
    return { title: slug };
  }
}

export default async function AgentPage({
  params,
}: {
  params: Promise<{ slug: string }>;
}) {
  const { slug } = await params;
  // Only 404 on a genuine 404 — see indexes/[slug]/page.tsx for the
  // explanation. Transient timeouts/5xx must NOT get cached as
  // "not found" by ISR.
  let agent;
  try {
    agent = await api.getAgent(slug);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) {
      notFound();
    }
    throw e;
  }
  const [signals, similar, benchmarks, mainModel] = await Promise.all([
    // null, not []: a failed call must not be cached as "no signals".
    api.agentSignals(slug, { window: "30d" }).catch(() => null),
    api.agentSimilar(slug, 6).catch(() => []),
    api.agentBenchmarks(slug).catch(() => null),
    mainModelOf(agent),
  ]);

  // JSON-LD structured data — schema.org/Dataset is the closest fit
  // since each agent is a thing-described-by-stats here.
  const jsonLd = {
    "@context": "https://schema.org",
    "@type": "Dataset",
    name: agent.name,
    description: descriptionWithoutName(agent.name, agent.description) ?? undefined,
    identifier: agent.slug,
    // schema.org URLs must be absolute; relative ones are ignored.
    url: `${SITE}/agents/${agent.slug}`,
    keywords: agent.tags.map((t) => t.value).join(", "),
    distribution: agent.github_repo
      ? [
          {
            "@type": "DataDownload",
            contentUrl: `https://github.com/${agent.github_repo}`,
          },
        ]
      : undefined,
  };

  return (
    <article>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }}
      />

      <div className="container pt-4">
        <BackLink
          href={agent.entity_kind === "foundation_model" ? "/models" : "/sectors"}
          label={agent.entity_kind === "foundation_model" ? "Models" : "Sectors"}
        />
      </div>

      <AgentLiveHeader agent={agent} />

      {mainModel && (
        <div className="container pt-6">
          <p className="rounded-md border border-border bg-card px-4 py-3 text-sm text-muted-foreground">
            OpenRouter lists this as a separate tier of{" "}
            <Link
              href={`/agents/${mainModel.slug}`}
              className="text-primary hover:underline"
            >
              {mainModel.name ?? "the main model"}
            </Link>
            . Its scores track this tier&apos;s own usage; the main model&apos;s
            page has the full picture.
          </p>
        </div>
      )}

      <div className="container py-8 md:py-12 space-y-12">
        {/* External + meta */}
        <section className="flex flex-wrap items-center gap-4 text-sm">
          {agent.github_repo && (
            <a
              href={`https://github.com/${agent.github_repo}`}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 text-muted-foreground hover:text-foreground"
            >
              <Github className="h-4 w-4" /> {agent.github_repo}
            </a>
          )}
          {agent.homepage_url && (
            <a
              href={agent.homepage_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 text-muted-foreground hover:text-foreground"
            >
              <ExternalLink className="h-4 w-4" /> Homepage
            </a>
          )}
          {agent.eligibility_reasons?.closed_source === true && (
            <Link
              href="/methodology#missing"
              className="text-muted-foreground underline decoration-dotted underline-offset-4 hover:text-foreground"
            >
              Closed source: how we score it
            </Link>
          )}
          <a
            href={`${process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8001"}/agents/${slug}/signals.csv?window=30d`}
            className="inline-flex items-center gap-1.5 text-muted-foreground hover:text-foreground"
            aria-label="Download raw signals (CSV, last 30 days)"
          >
            <Download className="h-4 w-4" /> Signals CSV
          </a>
          <span className="ml-auto text-xs text-muted-foreground">
            Discovered {relativeTime(agent.discovered_at)}
          </span>
        </section>

        {/* Unified score breakdown: time-series chart at the top,
            collapsible per-pillar contributions below. Each pillar
            row shows its current score, 24h delta, and (when
            expanded) every signal feeding it with raw + scaled
            values. Replaces the previous trio of "How computed",
            "Breakdown chart" and "What moved" panels — same data,
            one place. */}
        <ScoreBreakdownPanel slug={slug} agent={agent} signals={signals} initialBenchmarks={benchmarks} />

        {/* Foundation-model facts (only renders for FMs). The panel
            surfaces the OpenRouter metadata that's *not* used for
            scoring — context length, pricing, modality — so readers
            can still sanity-check what the model is. */}
        {agent.entity_kind === "foundation_model" && (
          <FmFactsPanel facts={agent.facts ?? {}} />
        )}

        {/* Benchmarks */}
        {benchmarks && benchmarks.length > 0 && (
          <section>
            <SectionHead label="Benchmarks" />
            <div className="overflow-hidden rounded-md border border-border bg-card">
              <table className="num w-full text-sm">
                <thead className="text-xs uppercase tracking-wider text-muted-foreground">
                  <tr className="border-b border-border">
                    <th className="px-4 py-2 text-left">Benchmark</th>
                    <th className="px-4 py-2 text-right">Score</th>
                    <th className="px-4 py-2 text-right">Max</th>
                    <th className="px-4 py-2 text-right">Captured</th>
                  </tr>
                </thead>
                <tbody>
                  {benchmarks.map((b) => (
                    <tr key={b.benchmark_id} className="border-b border-border last:border-b-0">
                      <td className="px-4 py-2 font-mono">{b.benchmark_name}</td>
                      <td className="px-4 py-2 text-right font-semibold">
                        {b.score.toFixed(2)}
                      </td>
                      <td className="px-4 py-2 text-right text-muted-foreground">
                        {b.max_score?.toFixed(2) ?? "—"}
                      </td>
                      <td className="px-4 py-2 text-right text-muted-foreground">
                        {relativeTime(b.captured_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {/* Similar */}
        {similar.length > 0 && (
          <section>
            <SectionHead
              label="Similar"
              hint="Agents whose descriptions are closest to this one"
            />
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {similar.map((s) => (
                <TickerCard key={s.agent.id} agent={s.agent} />
              ))}
            </div>
          </section>
        )}

        {/* Manipulation flags — only render if any are present. Quietly. */}
        {agent.manipulation_flags &&
          Object.keys(agent.manipulation_flags).length > 0 && (
            <section className="rounded-md border border-loss/40 bg-loss-subtle p-4">
              <div className="font-mono text-[10px] uppercase tracking-wider text-loss">
                Integrity flags
              </div>
              <ul className="mt-2 space-y-1 text-sm">
                {Object.entries(agent.manipulation_flags).map(([rule, body]) => (
                  <li key={rule} className="text-foreground/85">
                    <span className="font-mono text-xs">{rule}</span>{" "}
                    <span className="text-muted-foreground">
                      —{" "}
                      {(body as { reason?: string })?.reason ?? "flagged"}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}

        {/* Embeddable badge for the agent's author. Last on the page:
            it's for the project's maintainer, not most readers. */}
        <AgentBadgeSnippet slug={slug} />

        <div className="hairline pt-6 text-xs text-muted-foreground">
          {/* computed_at is when the score last changed: the scorer
              rechecks every agent at every update but only stores a
              new value when it moves (scoring/compute.py). */}
          AgentScore last changed{" "}
          {relativeTime(agent.score?.computed_at ?? null)}; it&apos;s
          rechecked at every update.{" "}
          {agent.score?.quality === null
            ? "Quality is Unrated — agent has no benchmark results yet."
            : null}
        </div>
      </div>
    </article>
  );
}

// For a "(free)" / "(batch)" / "(Fast)" OpenRouter tier of a model,
// the main model's page, if it has one. Such tiers are noindexed in
// favour of the main page (lib/indexable.ts) and link to it. null for
// anything else, including models that only exist as a free tier.
async function mainModelOf(
  a: { slug: string; name: string; entity_kind: string },
): Promise<{ slug: string; name: string | null } | null> {
  const base = variantBaseSlug(a);
  if (!base) return null;
  try {
    const b = await api.getAgent(base);
    return b.eligibility_status === "admitted" ? { slug: b.slug, name: b.name } : null;
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return null;
    // Couldn't check (timeout, 5xx). The main page almost always
    // exists, so treat it as existing: for a duplicate tier, noindex is
    // the safe side. The next render rechecks.
    return { slug: base, name: null };
  }
}

// Cut a blurb at a word boundary so the meta description doesn't end
// mid-word. Google shows roughly 155 characters of snippet.
function truncate(text: string, max: number): string {
  const clean = text.replace(/\s+/g, " ").trim().replace(/[.\s]+$/, "");
  if (clean.length <= max) return `${clean}.`;
  const cut = clean.slice(0, Math.max(0, max - 1));
  const lastSpace = cut.lastIndexOf(" ");
  return `${(lastSpace > max * 0.6 ? cut.slice(0, lastSpace) : cut).replace(/[,;:\s]+$/, "")}…`;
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
