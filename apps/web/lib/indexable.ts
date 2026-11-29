import type { ScoreEnvelope } from "@/lib/api-client";

// Is an agent page worth showing to search engines? Only once the scorer
// has real data for it: an adoption reading or a momentum value.
//
// Without either, the page is just the repo's one-line blurb, near-zero
// scores and "awaiting first reading" placeholders: automatically
// generated with nothing added, which Google's AdSense and search
// policies treat as low-value content. In Nov 2026 that was 381 of 3,450
// agents, all ranked below ~2,000. Those pages stay up and linked for
// visitors, but get noindex and stay out of the sitemap; they come back
// on their own once signals arrive.
export function agentHasRealSignals(
  score: ScoreEnvelope | null | undefined,
): boolean {
  return !!score && ((score.adoption ?? 0) > 0 || score.momentum != null);
}
