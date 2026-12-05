import { api, type AgentSummary } from "@/lib/api-client";

// One row of the /models board: only the fields the board reads.
// Model descriptions and tags are long and unused there, so they're
// dropped before the list is embedded in the server-rendered page.
export type ModelRow = Pick<AgentSummary, "id" | "slug" | "name" | "facts" | "score">;

function toRow(a: AgentSummary): ModelRow {
  const modality = a.facts?.modality;
  return {
    id: a.id,
    slug: a.slug,
    name: a.name,
    facts: modality ? { modality } : {},
    score: a.score,
  };
}

// Every admitted foundation model, best first. Used by the /models
// server render and by the board's in-browser fallback.
//
// The API caps a page at 500 and the catalogue is past that, so page
// until ``total``: a single 500-row request silently hid the
// lowest-ranked models and made the header count read 500.
export async function fetchAllModels(
  opts: { timeoutMs?: number } = {},
): Promise<ModelRow[]> {
  const PAGE = 500;
  const params = { entity_kind: "foundation_model", sort: "score", limit: PAGE } as const;
  const first = await api.listAgents(params, opts);
  const items = [...first.items];
  while (items.length < first.total) {
    const next = await api.listAgents({ ...params, offset: items.length }, opts);
    if (next.items.length === 0) break;
    items.push(...next.items);
  }
  return items.map(toRow);
}
