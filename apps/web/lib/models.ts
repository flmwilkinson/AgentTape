import { api, type AgentSummary } from "@/lib/api-client";

// The /models board's data: every admitted foundation model, sorted out
// into what a reader means by "a model".
//
// OpenRouter lists many models more than once: a ":batch" or ":tee"
// billing tier, a ":free" tier, dated snapshots ("deepseek-v4-pro-0813"
// beside "deepseek-v4-pro"), a "-preview" beside the release, and
// "~…-latest" aliases that point at
// whichever model is newest. It also retires models we admitted long
// ago, and serves image and audio generators that don't belong in a
// ranking of text models. In December 2026 the 685 admitted models
// were 303 current text models, 17 image or audio models, 176 variant
// rows and 253 models OpenRouter no longer serves.
//
// The catalogue (openrouter.ai/api/v1/models) says which models are
// still served, what each one outputs, whether its weights are open
// and whether it reasons. About half our models lost their stored
// OpenRouter facts to an old retention bug, so the catalogue is read
// here directly, matched on the OpenRouter id (from the facts, or the
// model's homepage URL, which is its OpenRouter page).

export type ModelOutput = "text" | "image" | "audio" | "video";

export type ModelRow = Pick<AgentSummary, "id" | "slug" | "name" | "facts" | "score"> & {
  // What the model produces. "text" when unknown.
  output: ModelOutput;
  // From the catalogue; null when it couldn't be read.
  open: boolean | null;
  reasoning: boolean | null;
  // In the catalogue's list of served models. Always false when the
  // catalogue couldn't be read, so nothing is hidden on a bad fetch.
  retired: boolean;
  // Set on rows that repeat another model: "batch", "free", "tee",
  // "snapshot", "preview", "alias" or "router". ``base`` is the main row's slug
  // where there is one.
  variant: string | null;
  base: string | null;
  // On a main row: the variant tiers folded into it.
  variants: string[];
  // Blended $ per million tokens from the catalogue (see blendedPrice),
  // or null when free, unpriced or not in the catalogue.
  price: number | null;
};

type CatalogueEntry = {
  id: string;
  architecture?: { output_modalities?: string[]; input_modalities?: string[]; modality?: string };
  is_open_weight?: boolean;
  supported_parameters?: string[];
  reasoning?: unknown;
  pricing?: { prompt?: string; completion?: string; input_cache_read?: string };
};

// Artificial Analysis's blend: 7 parts cached input, 2 parts fresh
// input, 1 part output. Agent and coding workloads resend a long,
// mostly cached prompt every turn, so the cache-read price is most of
// what they pay. A model without a cache price pays input for those 7
// parts. Same rule as the ingestion's openrouter_pricing, so the board
// shows the price Efficiency is scored on.
export function blendedPrice(pricing: CatalogueEntry["pricing"]): number | null {
  const prompt = Number(pricing?.prompt);
  const completion = Number(pricing?.completion);
  if (!(prompt > 0) || !(completion > 0)) return null;
  let cached = Number(pricing?.input_cache_read);
  if (!(cached > 0) || cached > prompt) cached = prompt;
  return ((7 * cached + 2 * prompt + completion) / 10) * 1_000_000;
}

// Listed on the board by default: a model in its own right that
// OpenRouter still serves.
export function isMainModel(m: ModelRow): boolean {
  return !m.variant && !m.retired;
}

// The price-quality frontier: models no model of equal-or-better
// Quality undercuts on price. "Equal" allows ``tolerance`` points of
// Quality, as the scorer does, so a model isn't called poor value next
// to one that is cheaper but scored a little lower. Pass the rows to
// compare (one output's main models); unscored or unpriced rows are
// left out.
export function bestValueSlugs(rows: ModelRow[], tolerance = 2): Set<string> {
  const priced: { slug: string; q: number; p: number }[] = [];
  for (const m of rows) {
    const q = m.score?.quality;
    if (m.price != null && q != null) priced.push({ slug: m.slug, q, p: m.price });
  }
  priced.sort((a, b) => a.q - b.q);
  // cheapest[i] = lowest price among models at or above priced[i].q
  const cheapest = priced.map((x) => x.p);
  for (let i = cheapest.length - 2; i >= 0; i--) {
    cheapest[i] = Math.min(cheapest[i], cheapest[i + 1]);
  }
  const out = new Set<string>();
  for (const x of priced) {
    // First model with Quality >= x.q - tolerance (binary search).
    let lo = 0;
    let hi = priced.length;
    while (lo < hi) {
      const mid = Math.floor((lo + hi) / 2);
      if (priced[mid].q < x.q - tolerance) lo = mid + 1;
      else hi = mid;
    }
    if (x.p <= cheapest[lo]) out.add(x.slug);
  }
  return out;
}

// "$12", "$2.94", "$0.20", "$0.069": two significant figures below $0.10.
export function formatPrice(price: number | null): string {
  if (price == null) return "—";
  if (price >= 10) return `$${price.toFixed(0)}`;
  if (price >= 0.1) return `$${price.toFixed(2)}`;
  return `$${Number(price.toPrecision(2))}`;
}

const CATALOGUE = "https://openrouter.ai/api/v1/models";

// Every admitted foundation model, best first, classified. Used by the
// /models server render and by the board's in-browser fallback.
//
// The API caps a page at 500 and the catalogue is past that, so page
// until ``total``: a single 500-row request silently hid the
// lowest-ranked models and made the header count read 500.
export async function fetchAllModels(
  opts: { timeoutMs?: number } = {},
): Promise<ModelRow[]> {
  const [agents, catalogue] = await Promise.all([
    fetchAgents(opts),
    fetchCatalogue(opts.timeoutMs ?? 10_000),
  ]);
  return classifyModels(agents, catalogue);
}

async function fetchAgents(opts: { timeoutMs?: number }): Promise<AgentSummary[]> {
  const PAGE = 500;
  const params = { entity_kind: "foundation_model", sort: "score", limit: PAGE } as const;
  const first = await api.listAgents(params, opts);
  const items = [...first.items];
  while (items.length < first.total) {
    const next = await api.listAgents({ ...params, offset: items.length }, opts);
    if (next.items.length === 0) break;
    items.push(...next.items);
  }
  return items;
}

// The OpenRouter catalogue, or null if it can't be read. ~1 MB, so the
// server caches it for an hour (under Next's 2 MB fetch-cache limit).
async function fetchCatalogue(timeoutMs: number): Promise<CatalogueEntry[] | null> {
  try {
    const r = await fetch(CATALOGUE, {
      signal: AbortSignal.timeout(timeoutMs),
      next: { revalidate: 3600 },
    } as RequestInit);
    if (!r.ok) return null;
    const body = (await r.json()) as { data?: CatalogueEntry[] };
    return Array.isArray(body.data) && body.data.length > 0 ? body.data : null;
  } catch {
    return null;
  }
}

// The model's OpenRouter id: from its facts, else from its homepage
// (https://openrouter.ai/<id>), which every catalogue admission has.
export function openRouterId(
  a: Pick<AgentSummary, "facts" | "homepage_url">,
): string | null {
  const fromFacts = a.facts?.openrouter_id;
  if (typeof fromFacts === "string" && fromFacts) return fromFacts;
  const m = /^https:\/\/openrouter\.ai\/(.+)$/.exec(a.homepage_url ?? "");
  return m ? decodeURIComponent(m[1]) : null;
}

// Dated snapshot tails: -0813, -2502, -20260420, -2025-04-16.
const SNAPSHOT_TAIL = /-(\d{4}|\d{6}|\d{8}|\d{4}-\d{2}-\d{2})$/;

export function classifyModels(
  agents: AgentSummary[],
  catalogue: CatalogueEntry[] | null,
): ModelRow[] {
  const served = new Map<string, CatalogueEntry>();
  for (const m of catalogue ?? []) if (m?.id) served.set(m.id, m);

  const ids = agents.map(openRouterId);
  const slugById = new Map<string, string>();
  agents.forEach((a, i) => {
    const id = ids[i];
    if (id && !slugById.has(id)) slugById.set(id, a.slug);
  });

  const rows: ModelRow[] = agents.map((a, i) => {
    const id = ids[i] ?? "";
    const entry = served.get(id) ?? served.get(id.split(":")[0]);
    const { variant, base } = variantOf(a, id, slugById);
    return {
      id: a.id,
      slug: a.slug,
      name: a.name,
      facts: compactFacts(a.facts, entry),
      score: a.score,
      output: outputOf(a, entry),
      open: typeof entry?.is_open_weight === "boolean" ? entry.is_open_weight : null,
      reasoning: entry
        ? Boolean(entry.reasoning) || (entry.supported_parameters ?? []).includes("reasoning")
        : null,
      retired: catalogue != null && id !== "" && !served.has(id),
      variant,
      base,
      variants: [],
      // The row's own listing: a ":free" row is free even when its
      // paid stem is in the catalogue.
      price: blendedPrice(served.get(id)?.pricing),
    };
  });

  const bySlug = new Map(rows.map((r) => [r.slug, r]));
  for (const r of rows) {
    if (!r.variant || !r.base) continue;
    const main = bySlug.get(r.base);
    if (main && !main.variants.includes(r.variant)) main.variants.push(r.variant);
  }
  return rows;
}

function variantOf(
  a: Pick<AgentSummary, "slug" | "name">,
  id: string,
  slugById: Map<string, string>,
): { variant: string | null; base: string | null } {
  if (id.startsWith("openrouter/")) return { variant: "router", base: null };
  if (id.startsWith("~") || /-latest(:|$)/.test(id) || a.slug.endsWith("-latest")) {
    return { variant: "alias", base: null };
  }
  const [stem, tier] = id.split(":");
  if (tier) {
    // A tier is folded into its main model when we list that model.
    // Some models exist only as ":free"; those are the main row.
    const base = slugById.get(stem);
    if (base && base !== a.slug) return { variant: tier.toLowerCase(), base };
  }
  const undated = stem.replace(SNAPSHOT_TAIL, "");
  if (undated !== stem) {
    const base = slugById.get(undated);
    if (base && base !== a.slug) return { variant: "snapshot", base };
  }
  // A "-preview" listing once the released model is listed too.
  if (stem.endsWith("-preview")) {
    const base = slugById.get(stem.slice(0, -"-preview".length));
    if (base && base !== a.slug) return { variant: "preview", base };
  }
  // Rows without an OpenRouter id still carry their tier in the name.
  const m = /\((free|batch|fast)\)\s*$/i.exec(a.name);
  if (m) {
    const suffix = `-${m[1].toLowerCase()}`;
    if (a.slug.endsWith(suffix)) {
      return { variant: m[1].toLowerCase(), base: a.slug.slice(0, -suffix.length) };
    }
  }
  return { variant: null, base: null };
}

function outputOf(
  a: Pick<AgentSummary, "name" | "facts">,
  entry: CatalogueEntry | undefined,
): ModelOutput {
  const outs =
    entry?.architecture?.output_modalities ??
    (typeof a.facts?.modality === "string"
      ? (a.facts.modality as string).split("->")[1]?.split("+")
      : undefined);
  if (outs && outs.length > 0) {
    if (outs.includes("image")) return "image";
    if (outs.includes("audio")) return "audio";
    if (outs.includes("video")) return "video";
    return "text";
  }
  // No catalogue entry or facts (retired, facts lost): go by the name.
  const n = a.name.toLowerCase();
  if (/\bimage\b|nano banana|imagen|dall-e|flux\b/.test(n)) return "image";
  if (/\baudio\b|\blyria\b|\btts\b/.test(n)) return "audio";
  return "text";
}

// The facts the board reads. Model descriptions and the rest of the
// facts are long and unused there, so they're dropped before the list
// is embedded in the server-rendered page.
// Models whose stored facts were lost take the catalogue's modality.
function compactFacts(
  facts: Record<string, unknown> | undefined,
  entry: CatalogueEntry | undefined,
): Record<string, unknown> {
  const modality = facts?.modality ?? entry?.architecture?.modality;
  return modality ? { modality } : {};
}
