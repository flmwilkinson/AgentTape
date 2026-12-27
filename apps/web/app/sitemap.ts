import type { MetadataRoute } from "next";
import { api, type AgentSummary } from "@/lib/api-client";
import { ARTICLES } from "@/lib/articles";
import { agentIsIndexable } from "@/lib/indexable";

const SITE = process.env.NEXT_PUBLIC_SITE_URL ?? "https://agenttape.com";

// next.js sitemap. Includes every static surface, every index, and
// every admitted agent whose page is indexable (see lib/indexable.ts).
// Capped at 50K URLs by spec; we're nowhere near that.

// Without this the sitemap would be built once at deploy and never
// pick up newly admitted agents until the next deploy.
export const revalidate = 3600;

// The hourly regeneration pages through ~35 agent-list calls; give
// it room (60s is within every Vercel plan's limit). If it
// still runs out, ISR keeps serving the previous sitemap.
export const maxDuration = 60;

export default async function sitemap(): Promise<MetadataRoute.Sitemap> {
  const now = new Date();

  const staticPaths: MetadataRoute.Sitemap = [
    "/",
    "/about",
    "/indexes",
    "/models",
    "/trending",
    "/new",
    "/compare",
    "/methodology",
    "/top/coding-agents",
    "/top/browser-agents",
    "/top/foundation-models",
    "/top/open-source-ai-agents",
    "/top/mcp-servers",
    "/articles",
    "/articles/this-week",
    "/sectors",
    "/privacy",
    "/terms",
    "/contact",
  ].map((path) => ({
    url: `${SITE}${path}`,
    lastModified: now,
    changeFrequency: path === "/" ? "always" : "hourly",
    priority: path === "/" ? 1.0 : path === "/about" ? 0.9 : 0.7,
  }));

  // Indexes — small set (≈6 entries) but each is high-value.
  let indexUrls: MetadataRoute.Sitemap = [];
  try {
    const indexes = await api.listIndexes();
    indexUrls = indexes.map((i) => ({
      url: `${SITE}/indexes/${i.slug}`,
      lastModified: now,
      changeFrequency: "hourly",
      priority: 0.8,
    }));
  } catch {
    // API unavailable at build time — ship the sitemap without index pages.
  }

  // Agents — every admitted agent whose page is indexable gets its own
  // URL; the rest are left out (and noindexed on their page), see
  // lib/indexable.ts. The API caps a page at 100, so page
  // through the rest in batches of 5 to keep the burst off the API:
  // Search Console shows agent pages are where nearly all search traffic
  // lands, and agents outside the top 100 were only discoverable via
  // internal links.
  //
  // A partial list must never replace a complete one. Each page takes
  // ~4s, and five at once regularly crossed the 8s SSR timeout; the old
  // code skipped any page that failed, so the hourly regeneration
  // silently dropped random chunks (at one point ranks 101-1000, the
  // best agents after the top 100). Now each call gets 25s, and at
  // runtime any failure throws so ISR keeps serving the last complete
  // sitemap. At build, apiFetch already retries with a longer timeout;
  // a page that still fails is skipped rather than failing the deploy.
  const BUILD = process.env.NEXT_PHASE === "phase-production-build";
  const PAGE = 100;
  const MAX_PAGES = 50; // 5,000 agents; the sitemap spec allows 50K URLs.
  const toUrl = (a: AgentSummary): MetadataRoute.Sitemap[number] => ({
    url: `${SITE}/agents/${a.slug}`,
    lastModified: a.score?.computed_at ? new Date(a.score.computed_at) : now,
    changeFrequency: "daily",
    priority: 0.6,
  });
  // Paged by discovery date, not score. Scores change while we page
  // (the scorer runs several times an hour, and since scoring v2 many agents tie), so
  // score-ordered offset paging shifted agents across page boundaries
  // and silently skipped some: in Dec 2026 about 90 indexable agents
  // were missing per build. Discovery order only changes when a new
  // agent is admitted, which lands at the front and can only cause a
  // duplicate (deduped below), never a skip.
  const listPage = (offset: number) =>
    api.listAgents(
      { limit: PAGE, offset, sort: "discovered" },
      { timeoutMs: BUILD ? undefined : 25_000 },
    );
  // Every admitted agent first, then the filter: a "(free)" model tier
  // is only a duplicate if its main model is also listed.
  const agents: AgentSummary[] = [];
  try {
    const first = await listPage(0);
    agents.push(...first.items);
    const pages = Math.min(Math.ceil(first.total / PAGE), MAX_PAGES);
    for (let start = 1; start < pages; start += 5) {
      const batch = await Promise.all(
        Array.from({ length: Math.min(5, pages - start) }, (_, i) =>
          listPage((start + i) * PAGE)
            .then((r) => r.items)
            .catch((e) => {
              if (!BUILD) throw e;
              return [] as AgentSummary[];
            }),
        ),
      );
      agents.push(...batch.flat());
    }
  } catch (e) {
    if (!BUILD) throw e;
    // At build: ship the sitemap without agents rather than fail the deploy.
  }

  // Articles — long-form SEO content. Each gets a dedicated URL with
  // its publish date as lastmod so search engines respect the freshness.
  const articleUrls: MetadataRoute.Sitemap = ARTICLES.map((a) => ({
    url: `${SITE}/articles/${a.slug}`,
    lastModified: new Date(a.published_at),
    changeFrequency: "monthly",
    priority: 0.7,
  }));

  // Scores can move between page fetches, shifting an agent across a
  // page boundary; drop any duplicate URLs that produces.
  const slugs = new Set(agents.map((a) => a.slug));
  const seen = new Set<string>();
  const agentUrls = agents
    .filter((a) => agentIsIndexable(a, (s) => slugs.has(s)))
    .map(toUrl)
    .filter((u) => !seen.has(u.url) && !!seen.add(u.url));

  return [...staticPaths, ...indexUrls, ...agentUrls, ...articleUrls];
}
