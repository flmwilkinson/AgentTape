import { ModelsBoard } from "@/components/models-board";
import { fetchAllModels, type ModelRow } from "@/lib/models";

// The foundation-model board. The list is fetched here on the server
// and cached for 5 minutes, so visitors and crawlers get every model
// in the HTML instead of an empty board waiting on a ~3s API call from
// the browser (which timed out at 2s and showed "0 today").
//
// Metadata lives in layout.tsx.
export const revalidate = 300;

export default async function ModelsPage() {
  const BUILD = process.env.NEXT_PHASE === "phase-production-build";
  let initial: ModelRow[] | null = null;
  try {
    initial = await fetchAllModels();
  } catch (e) {
    // At runtime, throwing makes ISR keep serving the last good page.
    // At build there is no last good page: ship the board without data
    // (it then fetches in the browser) rather than fail the deploy.
    if (!BUILD) throw e;
  }
  return <ModelsBoard initial={initial} />;
}
