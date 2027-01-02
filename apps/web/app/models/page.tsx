import { ModelsBoard } from "@/components/models-board";
import { QuickAnswer } from "@/components/live-answers";
import { scoresAsOf } from "@/lib/as-of";
import { rankByScore, topThree } from "@/lib/live-answers";
import { fetchAllModels, isMainModel, type ModelRow } from "@/lib/models";

// The foundation-model board. The list is fetched here on the server
// and cached, so visitors and crawlers get every model
// in the HTML instead of an empty board waiting on a ~3s API call from
// the browser (which timed out at 2s and showed "0 today").
//
// Metadata lives in layout.tsx.
export const revalidate = 1800;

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
  const text = (initial ?? []).filter((r) => isMainModel(r) && r.output === "text");
  return (
    <ModelsBoard
      initial={initial}
      answer={
        <QuickAnswer
          noun="AI models"
          leaders={{ top: topThree(rankByScore(text)), mover: null }}
          asOf={await scoresAsOf()}
          className="mt-3"
        />
      }
    />
  );
}
