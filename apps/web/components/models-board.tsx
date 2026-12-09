"use client";

import Link from "next/link";
import { useMemo, useState, type MouseEventHandler } from "react";
import { useQuery } from "@tanstack/react-query";
import { cn } from "@/lib/utils";
import { formatScore } from "@/lib/format";
import {
  bestValueSlugs,
  fetchAllModels,
  formatPrice,
  type ModelOutput,
  type ModelRow,
} from "@/lib/models";
import { CompareTrayToggle } from "@/components/compare-tray";
import { Dropdown } from "@/components/dropdown";
import { MobileRankList, type MobileRankItem } from "@/components/mobile-rank-list";
import { MoverChip } from "@/components/mover-chip";
import { RankArrow } from "@/components/rank-arrow";
import { TableSkeleton } from "@/components/skeleton";
import { ToggleGroup } from "@/components/toggle-group";
import { WatchToggle } from "@/components/watch-toggle";

// Foundation-model board, rendered by app/models/page.tsx.
//
// One ranking per kind of output (text, image, audio and video), each
// listing a model once: billing tiers (":batch", ":free", ":tee"),
// dated snapshots and "-latest" aliases are folded into the main
// model, and models OpenRouter no longer serves are left out. Both
// come back with "Show variants". lib/models.ts does the sorting-out.
// Filters then narrow on what a buyer asks: who makes it, can it
// think, can it see, am I paying. Slug prefixes are derived from the
// OpenRouter provider id (e.g. mistral/ministral-3-8b →
// "mistral-ministral-3-8b") so family detection is straight prefix
// match against the real data, not the OpenRouter URL form.

const FAMILIES: { v: string; label: string }[] = [
  { v: "", label: "Any" },
  { v: "openai", label: "OpenAI" },
  { v: "anthropic", label: "Anthropic" },
  { v: "google", label: "Google" },
  { v: "meta", label: "Meta" },
  { v: "mistral", label: "Mistral" },
  { v: "qwen", label: "Qwen" },
  { v: "deepseek", label: "DeepSeek" },
  { v: "xai", label: "xAI" },
  { v: "nvidia", label: "NVIDIA" },
  { v: "amazon", label: "Amazon" },
  { v: "perplexity", label: "Perplexity" },
  { v: "minimax", label: "MiniMax" },
  { v: "moonshotai", label: "Moonshot" },
  { v: "z", label: "Z.ai" },
  { v: "nous", label: "Nous" },
  { v: "other", label: "Other" },
];

const TIERS = [
  { v: "", label: "Any" },
  { v: "free", label: "Free" },
  { v: "paid", label: "Paid" },
] as const;

const REASONING = [
  { v: "", label: "All" },
  { v: "reasoning", label: "Reasoning" },
  { v: "non-reasoning", label: "Standard" },
] as const;

const OUTPUTS: { v: ModelOutput | "media"; label: string }[] = [
  { v: "text", label: "Text" },
  { v: "image", label: "Image" },
  { v: "media", label: "Audio & video" },
];

const MODALITIES = [
  { v: "", label: "Any" },
  { v: "text", label: "Text-only" },
  { v: "image", label: "Vision" },
  { v: "audio", label: "Audio" },
  { v: "video", label: "Video" },
  { v: "multimodal", label: "Multimodal" },
] as const;

const OPENNESS = [
  { v: "", label: "All" },
  { v: "open", label: "Open weights" },
  { v: "closed", label: "Closed" },
] as const;

const VALUE = [
  { v: "", label: "All" },
  { v: "best", label: "Best value" },
] as const;

const BEST_VALUE_TITLE =
  "Best value: no model with equal or better Quality (within 2 points) costs less per token";
const PRICE_TITLE =
  "Blended $ per million tokens: 7 parts cached input, 2 parts input, 1 part output, from OpenRouter";

// Open-weights families. Conservative — vendors who actually publish
// model weights / accept self-hosting. Closed providers (OpenAI,
// Anthropic, Google) sit in the complement.
const OPEN_FAMILIES = new Set([
  "meta",
  "mistral",
  "qwen",
  "deepseek",
  "nvidia",
  "moonshotai",
  "minimax",
  "nous",
  "z",
  "sao10k",
]);

const REASONING_TOKENS = [
  "reasoning",
  "thinking",
  "-r1",
  "-o1",
  "-o3",
  "-o4",
  "-o5",
  "deep-research",
];

function familyOf(slug: string): string {
  const head = slug.split("-", 1)[0].toLowerCase();
  if (FAMILIES.some((f) => f.v === head)) return head;
  return "other";
}

// A free tier: the row itself, or a ":free" tier folded into it.
function isFree(m: ModelRow): boolean {
  return (
    /\(free\)/i.test(m.name) ||
    /-free$/.test(m.slug) ||
    m.variant === "free" ||
    m.variants.includes("free")
  );
}

// OpenRouter's catalogue says; the name tokens are the fallback for
// models it no longer lists.
function isReasoning(m: ModelRow): boolean {
  if (m.reasoning != null) return m.reasoning;
  const blob = `${m.name} ${m.slug}`.toLowerCase();
  return REASONING_TOKENS.some((tok) => blob.includes(tok));
}

function isOpen(m: ModelRow): boolean {
  return m.open ?? OPEN_FAMILIES.has(familyOf(m.slug));
}

function inOutputTab(m: ModelRow, tab: string): boolean {
  return tab === "media" ? m.output === "audio" || m.output === "video" : m.output === tab;
}

// Listed on the board by default: a model in its own right that
// OpenRouter still serves.
function isMain(m: ModelRow): boolean {
  return !m.variant && !m.retired;
}

const VARIANT_LABEL: Record<string, string> = {
  batch: "batch tier",
  free: "free tier",
  tee: "TEE tier",
  snapshot: "dated snapshot",
  preview: "preview",
  alias: "alias",
  router: "router",
  fast: "fast tier",
};

function labelBitsFor(m: ModelRow, bestValue = false): string[] {
  const bits: string[] = bestValue ? ["best value"] : [];
  bits.push(familyOf(m.slug));
  if (isOpen(m)) bits.push("open");
  if (isFree(m)) bits.push("free");
  if (isReasoning(m)) bits.push("reasoning");
  if (isMultimodal(modalityOf(m.facts))) bits.push("multimodal");
  if (m.retired) bits.push("retired");
  if (m.variant) bits.push(VARIANT_LABEL[m.variant] ?? m.variant);
  return bits;
}

function modalityOf(facts: Record<string, unknown>): string {
  return ((facts.modality as string | undefined) ?? "text->text").toLowerCase();
}

function isMultimodal(modality: string): boolean {
  // Anything with 2+ input types (text + image / audio / video / file).
  const inputs = modality.split("->")[0];
  return /\+/.test(inputs);
}

// Sortable columns on the FM board. ``"rank"`` is the default —
// it orders by ``score.rank_now`` which mirrors AgentScore. The
// pillar values sort by that single pillar DESC with nulls last,
// so a user can ask "which model is best by Quality alone?" or
// "which is cheapest per intelligence?" without leaving the page.
type SortKey =
  | "rank"
  | "agent_score"
  | "adoption"
  | "quality"
  | "momentum"
  | "efficiency"
  | "price";

// Mobile sort pill labels. Kept short so all 5 fit on a 360px-wide
// phone without scroll. ``rank`` and ``agent_score`` collapse to one
// "Score" pill (clicking the active pill reverts to rank, which is
// what most users want — "stop sorting by this pillar").
// Rows shown before "Show all".
const INITIAL_ROWS = 100;

const SORT_OPTIONS: { key: SortKey; label: string }[] = [
  { key: "rank", label: "Score" },
  { key: "adoption", label: "Adopt" },
  { key: "quality", label: "Quality" },
  { key: "efficiency", label: "Eff" },
  { key: "price", label: "Price" },
  { key: "momentum", label: "Mom" },
];

export function ModelsBoard({ initial }: { initial: ModelRow[] | null }) {
  const [output, setOutput] = useState<string>("text");
  const [includeHidden, setIncludeHidden] = useState(false);
  const [family, setFamily] = useState<string>("");
  const [tier, setTier] = useState<string>("");
  const [reasoning, setReasoning] = useState<string>("");
  const [modality, setModality] = useState<string>("");
  const [openness, setOpenness] = useState<string>("");
  const [value, setValue] = useState<string>("");
  const [sortBy, setSortBy] = useState<SortKey>("rank");
  // The first rows only, until asked for the rest. All ~680 rendered
  // twice over (table + mobile list) came to 4.4 MB of HTML once the
  // board was server-rendered. Filters still search every model.
  const [showAll, setShowAll] = useState(false);

  // The list arrives server-rendered (``initial``), so the board shows
  // real models with no request from the browser. Fetching here is the
  // fallback for when the server render couldn't reach the API. That
  // request takes ~3s, past the 2s default browser timeout, which is
  // what left the page reading "0 today" for every visitor; it gets
  // its own longer timeout.
  const { data, isLoading, isError } = useQuery({
    queryKey: ["fm-list"],
    queryFn: () => fetchAllModels({ timeoutMs: 20_000 }),
    initialData: initial ?? undefined,
    // Matches the page's 5-minute ISR window, so a server-rendered
    // list isn't refetched the moment it hydrates.
    staleTime: 5 * 60_000,
  });

  const all = useMemo(() => data ?? [], [data]);

  // Models per output tab, and how many rows "Show variants" would add.
  const tabCounts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const o of OUTPUTS) c[o.v] = all.filter((m) => isMain(m) && inOutputTab(m, o.v)).length;
    return c;
  }, [all]);
  const hiddenInTab = useMemo(
    () => all.filter((m) => !isMain(m) && inOutputTab(m, output)).length,
    [all, output],
  );

  // Rank within the tab's main list, by AgentScore. The API's rank_now
  // counts every row, variants and retired models included, so the
  // board numbered its first ten #1, #3, #4, #5, #8...
  const boardRank = useMemo(() => {
    const ranked = all
      .filter((m) => isMain(m) && inOutputTab(m, output) && m.score?.agent_score != null)
      .sort((a, b) => (b.score?.agent_score ?? 0) - (a.score?.agent_score ?? 0));
    return new Map(ranked.map((m, i) => [m.slug, i + 1]));
  }, [all, output]);

  // The tab's price-quality frontier, over its main models whatever
  // the other filters, so filtering by family doesn't move the marker.
  const bestValue = useMemo(
    () => bestValueSlugs(all.filter((m) => isMain(m) && inOutputTab(m, output))),
    [all, output],
  );

  const filtered = useMemo(() => {
    let out: ModelRow[] = all.filter(
      (m) => inOutputTab(m, output) && (includeHidden || isMain(m)),
    );
    if (family) out = out.filter((m) => familyOf(m.slug) === family);
    if (tier === "free") out = out.filter((m) => isFree(m));
    if (tier === "paid") out = out.filter((m) => !isFree(m));
    if (reasoning === "reasoning") {
      out = out.filter((m) => isReasoning(m));
    } else if (reasoning === "non-reasoning") {
      out = out.filter((m) => !isReasoning(m));
    }
    if (modality) {
      out = out.filter((m) => {
        const mod = modalityOf(m.facts);
        if (modality === "multimodal") return isMultimodal(mod);
        if (modality === "text") return !isMultimodal(mod);
        // image / audio / video — substring match on input side.
        const inputs = mod.split("->")[0];
        return inputs.includes(modality);
      });
    }
    if (openness === "open") {
      out = out.filter((m) => isOpen(m));
    } else if (openness === "closed") {
      out = out.filter((m) => !isOpen(m));
    }
    if (value === "best") out = out.filter((m) => bestValue.has(m.slug));
    // Sort. ``rank`` (default) preserves the composite-score
    // ranking that powers the displayed #-column. Pillar sorts
    // (quality / efficiency / etc.) re-rank by that single value
    // DESC with nulls last — handles "Unrated" cleanly.
    out = [...out].sort((a, b) => {
      if (sortBy === "rank") {
        // Ranked models first, by board rank; variants and retired
        // models (shown with "Show variants") after them, by score.
        const ra = boardRank.get(a.slug);
        const rb = boardRank.get(b.slug);
        if (ra != null && rb != null) return ra - rb;
        if (ra != null) return -1;
        if (rb != null) return 1;
        return (b.score?.agent_score ?? 0) - (a.score?.agent_score ?? 0);
      }
      if (sortBy === "price") {
        // Cheapest first, unpriced last.
        if (a.price == null && b.price == null) return 0;
        if (a.price == null) return 1;
        if (b.price == null) return -1;
        return a.price - b.price;
      }
      // Pillar sort: DESC, nulls last.
      const va = a.score?.[sortBy];
      const vb = b.score?.[sortBy];
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      return vb - va;
    });
    return out;
  }, [all, output, includeHidden, boardRank, bestValue, family, tier, reasoning, modality, openness, value, sortBy]);

  const totalCount = tabCounts[output] ?? 0;
  const visible = showAll ? filtered : filtered.slice(0, INITIAL_ROWS);

  function clearAll() {
    setFamily("");
    setTier("");
    setReasoning("");
    setModality("");
    setOpenness("");
    setValue("");
    setIncludeHidden(false);
  }

  return (
    <div className="container py-8 md:py-12 space-y-8">
      <header>
        <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
          Foundation models
        </div>
        <h1 className="editorial mt-2 text-3xl font-semibold leading-tight md:text-5xl md:leading-[1.05]">
          The model board.
        </h1>
        <p className="mt-3 max-w-2xl text-sm text-muted-foreground md:text-base">
          Every foundation model OpenRouter serves, ranked by AgentScore,
          one ranking per kind of output. Quality from benchmarks carries
          the most weight; see the{" "}
          <Link href="/methodology#score" className="text-primary hover:underline">
            methodology
          </Link>
          . Batch, free and TEE tiers, dated snapshots, previews and
          retired models are folded away; &ldquo;Show variants&rdquo;
          brings them back. &ldquo;Best value&rdquo; marks models that no
          model of equal or better Quality undercuts on price. The
          flagship index is{" "}
          <Link href="/indexes/fm-50" className="text-primary hover:underline">
            FM-50
          </Link>
          .
        </p>
      </header>

      <div className="flex flex-wrap items-center gap-3">
        <ToggleGroup
          label="Output"
          value={output}
          onChange={(v) => {
            setOutput(v);
            setShowAll(false);
          }}
          options={OUTPUTS.map((o) => ({
            v: o.v,
            label: tabCounts[o.v] ? `${o.label} ${tabCounts[o.v]}` : o.label,
          }))}
        />
        <button
          type="button"
          onClick={() => setIncludeHidden((x) => !x)}
          aria-pressed={includeHidden}
          className={cn(
            "rounded-md border px-3 py-1.5 text-xs font-mono uppercase tracking-wider transition-colors",
            includeHidden
              ? "border-foreground bg-subtle text-foreground"
              : "border-border bg-card text-muted-foreground hover:text-foreground",
          )}
          title="Batch, free and TEE tiers, dated snapshots, previews, aliases and models OpenRouter no longer serves"
        >
          {includeHidden ? "Hide" : "Show"} variants &amp; retired
          {hiddenInTab > 0 ? ` (${hiddenInTab})` : ""}
        </button>
      </div>

      <div className="-mt-4 flex flex-wrap items-center gap-3">
        {/* Family / Modality have many options → Dropdown. The
            three-option filters use ToggleGroup so the active choice
            is always visible without a click. */}
        <Dropdown label="Family" value={family} onChange={setFamily} options={FAMILIES.map((f) => ({ value: f.v, label: f.label }))} triggerWidth="min-w-[140px]" />
        <Dropdown label="Input" value={modality} onChange={setModality} options={MODALITIES.map((m) => ({ value: m.v, label: m.label }))} />
        <ToggleGroup label="Openness" value={openness} onChange={setOpenness} options={OPENNESS.map((o) => ({ v: o.v, label: o.label }))} />
        <ToggleGroup label="Pricing" value={tier} onChange={setTier} options={TIERS.map((t) => ({ v: t.v, label: t.label }))} />
        <ToggleGroup label="Mode" value={reasoning} onChange={setReasoning} options={REASONING.map((r) => ({ v: r.v, label: r.label }))} />
        <ToggleGroup label="Value" value={value} onChange={setValue} options={VALUE.map((o) => ({ v: o.v, label: o.label }))} />
        {(family || tier || reasoning || modality || openness || value) && (
          <button
            type="button"
            onClick={clearAll}
            className="text-xs font-mono uppercase tracking-wider text-muted-foreground hover:text-foreground"
          >
            Clear
          </button>
        )}
        <span className="ml-auto text-xs text-muted-foreground">
          {includeHidden
            ? `${filtered.length} of ${totalCount + hiddenInTab} rows (${hiddenInTab} variants and retired)`
            : `${filtered.length} of ${totalCount} models`}
        </span>
      </div>

      {/* Mobile-only sort pill row. Desktop has clickable column
          headers in the table below; mobile uses MobileRankList which
          has no headers to click, so this is the only way to sort on
          phones. ``flex-wrap`` so the pills break onto a second row
          rather than scroll off the side at narrow widths. */}
      <div className="-mt-3 flex flex-wrap items-center gap-1.5 md:hidden">
        <span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
          Sort
        </span>
        {SORT_OPTIONS.map((opt) => {
          const active =
            opt.key === "rank"
              ? sortBy === "rank" || sortBy === "agent_score"
              : sortBy === opt.key;
          return (
            <button
              key={opt.key}
              type="button"
              onClick={() =>
                setSortBy(active ? "rank" : (opt.key as SortKey))
              }
              className={cn(
                "rounded-md border px-2.5 py-1 text-xs font-mono uppercase tracking-wider transition-colors",
                active
                  ? "border-foreground bg-subtle text-foreground"
                  : "border-border bg-card text-muted-foreground hover:text-foreground",
              )}
            >
              {opt.label}
            </button>
          );
        })}
      </div>

      {isLoading ? (
        <section className="hidden overflow-x-auto rounded-md border border-border bg-card md:block">
          <table className="num w-full min-w-[640px] text-sm">
            <tbody>
              <TableSkeleton rows={8} cols={6} />
            </tbody>
          </table>
        </section>
      ) : isError && all.length === 0 ? (
        <section className="rounded-md border border-dashed border-border bg-card p-8 text-center">
          <p className="text-sm text-muted-foreground">
            The model list didn&apos;t load. Refresh the page to try again, or
            see the top 50 on{" "}
            <Link href="/indexes/fm-50" className="text-primary hover:underline">
              FM-50
            </Link>
            .
          </p>
        </section>
      ) : filtered.length === 0 ? (
        <section className="rounded-md border border-dashed border-border bg-card p-8 text-center">
          <p className="text-sm text-muted-foreground">
            No models match these filters. Try clearing one.
          </p>
        </section>
      ) : (
        <>
        <MobileRankList
          items={visible.map<MobileRankItem>((m) => {
            const labelBits = labelBitsFor(m, bestValue.has(m.slug));
            // When the user has chosen a single-pillar sort on mobile,
            // surface that pillar's value next to the AgentScore so
            // the ordering makes visual sense — otherwise a row whose
            // composite is mid-pack could appear near the top with
            // no explanation. ``rank`` and ``agent_score`` are the
            // default composite sort and don't need a chip.
            const pillarKey: SortKey | null =
              sortBy === "rank" || sortBy === "agent_score" ? null : sortBy;
            const pillarLabelByKey: Record<string, string> = {
              adoption: "Adopt",
              quality: "Q",
              efficiency: "Eff",
              momentum: "Mom",
              price: "$/M",
            };
            return {
              slug: m.slug,
              name: m.name,
              label: labelBits.join(" · "),
              rank: boardRank.get(m.slug) ?? null,
              score: m.score?.agent_score ?? null,
              delta24h: m.score?.delta_24h ?? null,
              rankDelta24h: m.score?.rank_delta_24h ?? null,
              pillarLabel: pillarKey ? pillarLabelByKey[pillarKey] : undefined,
              pillarValue:
                pillarKey && pillarKey !== "price" ? m.score?.[pillarKey] ?? null : undefined,
              pillarText: pillarKey === "price" ? formatPrice(m.price) : undefined,
            };
          })}
        />
        <section className="hidden overflow-x-auto rounded-md border border-border bg-card md:block">
          <table className="num w-full min-w-[640px] text-sm">
            <thead className="text-xs uppercase tracking-wider text-muted-foreground">
              <tr className="border-b border-border">
                <th className="px-3 py-2 text-right">Rank</th>
                <th className="px-3 py-2 text-left">Model</th>
                <th className="px-3 py-2 text-right">24h</th>
                <SortableHeader
                  label="Score"
                  active={sortBy === "rank" || sortBy === "agent_score"}
                  onClick={() => setSortBy(sortBy === "rank" ? "agent_score" : "rank")}
                />
                <th className="px-3 py-2 text-right">Δ24h</th>
                <SortableHeader
                  label="Adoption"
                  className="hidden md:table-cell"
                  active={sortBy === "adoption"}
                  onClick={() => setSortBy(sortBy === "adoption" ? "rank" : "adoption")}
                />
                <SortableHeader
                  label="Quality"
                  className="hidden md:table-cell"
                  active={sortBy === "quality"}
                  onClick={() => setSortBy(sortBy === "quality" ? "rank" : "quality")}
                />
                <SortableHeader
                  label="Eff"
                  className="hidden md:table-cell"
                  active={sortBy === "efficiency"}
                  onClick={() => setSortBy(sortBy === "efficiency" ? "rank" : "efficiency")}
                />
                <SortableHeader
                  label="$/M"
                  className="hidden md:table-cell"
                  title={`${PRICE_TITLE}. Sort cheapest first`}
                  active={sortBy === "price"}
                  onClick={() => setSortBy(sortBy === "price" ? "rank" : "price")}
                />
                <SortableHeader
                  label="Momentum"
                  className="hidden lg:table-cell"
                  active={sortBy === "momentum"}
                  onClick={() => setSortBy(sortBy === "momentum" ? "rank" : "momentum")}
                />
                <th className="px-3 py-2 text-center w-12">Cmp</th>
                <th className="px-3 py-2 text-center w-12">Watch</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((m) => {
                const labelBits = labelBitsFor(m);
                const best = bestValue.has(m.slug);
                const rank = boardRank.get(m.slug);
                const folded = m.variants.filter((v) => v !== "alias");
                return (
                  <tr
                    key={m.id}
                    className={cn(
                      "border-b border-border last:border-b-0",
                      !isMain(m) && "text-muted-foreground",
                    )}
                  >
                    <td className="px-3 py-2 text-right font-mono text-muted-foreground">
                      {rank != null ? `#${rank}` : "—"}
                    </td>
                    <td className="px-3 py-2">
                      <Link
                        href={`/agents/${m.slug}`}
                        className="font-sans font-medium hover:text-primary"
                      >
                        {m.name}
                      </Link>
                      <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
                        {best && (
                          <span className="text-primary" title={BEST_VALUE_TITLE}>
                            best value ·{" "}
                          </span>
                        )}
                        {labelBits.join(" · ")}
                        {folded.length > 0 && (
                          <span title="Folded into this row; Show variants lists them">
                            {" "}· also {folded.map((v) => VARIANT_LABEL[v] ?? v).join(", ")}
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="px-3 py-2 text-right">
                      <RankArrow
                        delta={m.score?.rank_delta_24h ?? null}
                        rankNow={m.score?.rank_now ?? null}
                      />
                    </td>
                    <td className="px-3 py-2 text-right font-semibold">
                      {formatScore(m.score?.agent_score ?? null)}
                    </td>
                    <td className="px-3 py-2 text-right">
                      {m.score?.delta_24h != null ? (
                        <MoverChip
                          delta={m.score.delta_24h}
                          unit="score"
                          variant="outline"
                        />
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right hidden md:table-cell">
                      {m.score?.adoption === null
                        ? "Unrated"
                        : m.score?.adoption?.toFixed(1) ?? "—"}
                    </td>
                    <td className="px-3 py-2 text-right text-muted-foreground hidden md:table-cell">
                      {m.score?.quality === null
                        ? "Unrated"
                        : m.score?.quality?.toFixed(1) ?? "—"}
                    </td>
                    <td className="px-3 py-2 text-right text-muted-foreground hidden md:table-cell">
                      {m.score?.efficiency === null
                        ? "Unrated"
                        : m.score?.efficiency?.toFixed(1) ?? "—"}
                    </td>
                    <td
                      className="px-3 py-2 text-right text-muted-foreground hidden md:table-cell"
                      title={m.price != null ? PRICE_TITLE : isFree(m) ? "Free" : "No price listed"}
                    >
                      {m.price == null && isFree(m) ? "Free" : formatPrice(m.price)}
                    </td>
                    <td className="px-3 py-2 text-right hidden lg:table-cell">
                      {m.score?.momentum === null
                        ? "Unrated"
                        : m.score?.momentum?.toFixed(1) ?? "—"}
                    </td>
                    <td className="px-3 py-2 text-center">
                      <CompareTrayToggle slug={m.slug} />
                    </td>
                    <td className="px-3 py-2 text-center">
                      <WatchToggle slug={m.slug} size="sm" />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </section>
        {visible.length < filtered.length && (
          <div className="text-center">
            <button
              type="button"
              onClick={() => setShowAll(true)}
              className="rounded-md border border-border bg-card px-4 py-2 text-sm hover:bg-subtle"
            >
              Show all {filtered.length} models
            </button>
          </div>
        )}
        </>
      )}
    </div>
  );
}


// Clickable column header that toggles a single-pillar sort on the
// models board. Visual treatment: active state gets a chevron and
// foreground color so users can see which sort is in effect.
function SortableHeader({
  label,
  active,
  onClick,
  className,
  title,
}: {
  label: string;
  active: boolean;
  onClick: MouseEventHandler<HTMLButtonElement>;
  className?: string;
  title?: string;
}) {
  return (
    <th
      className={cn(
        "px-3 py-2 text-right",
        className,
      )}
    >
      <button
        type="button"
        onClick={onClick}
        className={cn(
          "inline-flex items-center gap-1 uppercase tracking-wider transition-colors",
          active
            ? "text-foreground"
            : "hover:text-foreground",
        )}
        title={title ?? `Sort by ${label}`}
      >
        {label}
        <span
          aria-hidden
          className={cn(
            "transition-opacity",
            active ? "opacity-100" : "opacity-0",
          )}
        >
          ↓
        </span>
      </button>
    </th>
  );
}
