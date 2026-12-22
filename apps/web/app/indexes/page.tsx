import { api } from "@/lib/api-client";
import { ScoringChangeNote } from "@/components/scoring-change-note";
import { IndexCard } from "@/components/index-card";

// 5-minute ISR so cached HTML survives backend outages.
export const revalidate = 300;
export const metadata = {
  title: "AI Agent Indexes",
  description:
    "Stock-index-style baskets of AI agents and foundation models: composite values, constituents and 30-day history, updated live from public signals.",
  alternates: { canonical: "/indexes" },
};

export default async function IndexesPage() {
  const indexes = await api.listIndexes().catch(() => []);
  const histories = await Promise.all(
    indexes.map((i) =>
      api
        .indexHistory(i.slug, "30d")
        .then((rows) => ({ slug: i.slug, values: rows.map((r) => r.composite_value) }))
        .catch(() => ({ slug: i.slug, values: [] as number[] })),
    ),
  );
  const histBySlug = Object.fromEntries(histories.map((h) => [h.slug, h.values]));

  return (
    <div className="container py-8 md:py-12">
      <div className="mb-8">
        <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
          Indexes
        </div>
        <h1 className="editorial mt-2 text-3xl font-semibold leading-tight md:text-4xl">
          The market in {indexes.length || "a few"} numbers.
        </h1>
        <p className="mt-3 max-w-prose text-sm text-muted-foreground md:text-base">
          Each index is the average AgentScore of its members, all weighted
          equally. Members are re-picked every Monday, and every change is
          logged.
        </p>
        <ScoringChangeNote window="30d" className="mt-2 max-w-prose" />
      </div>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {indexes.map((i) => (
          <IndexCard key={i.id} index={i} history={histBySlug[i.slug] ?? []} />
        ))}
      </div>
    </div>
  );
}
