import { api, type Mover } from "@/lib/api-client";
import { TrendingBoard } from "@/components/trending-board";

// The default view is fetched here and cached, so the table is in the
// page's HTML. It used to be fetched by the browser on every visit, hit
// a 2s limit against a 3-6s API call, and show "No movers match".
// Metadata lives in layout.tsx.
export const revalidate = 1800;

export default async function TrendingPage() {
  let initial: Mover[] | null = null;
  try {
    initial = await api.movers("1d", 100, { direction: "up" });
  } catch (e) {
    // At runtime, throwing makes ISR keep the last good page. At build
    // there isn't one: ship the page and let the browser fetch.
    if (process.env.NEXT_PHASE !== "phase-production-build") throw e;
  }
  return <TrendingBoard initial={initial} />;
}
