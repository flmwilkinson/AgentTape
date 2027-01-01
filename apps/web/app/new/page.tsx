import { api, type AgentSummary } from "@/lib/api-client";
import { NewListingsFeed } from "@/components/new-listings-feed";

// Server-rendered first paint (see app/trending/page.tsx for why); the
// WebSocket feed adds later arrivals. Metadata lives in layout.tsx.
export const revalidate = 1800;

export default async function NewPage() {
  let initial: AgentSummary[] | null = null;
  try {
    initial = await api.recentDiscoveries(30);
  } catch (e) {
    if (process.env.NEXT_PHASE !== "phase-production-build") throw e;
  }
  return <NewListingsFeed initial={initial} />;
}
