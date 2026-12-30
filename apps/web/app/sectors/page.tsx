import { api } from "@/lib/api-client";
import { SectorsBoard } from "@/components/sectors-board";

// Server-rendered default view (see app/trending/page.tsx for why).
// Metadata lives in layout.tsx.
export const revalidate = 1800;

export default async function SectorsPage() {
  let initial: Awaited<ReturnType<typeof api.sectors>> | null = null;
  try {
    initial = await api.sectors("capability", "7d");
  } catch (e) {
    if (process.env.NEXT_PHASE !== "phase-production-build") throw e;
  }
  return <SectorsBoard initial={initial} />;
}
