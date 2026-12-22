// The last time the scoring formula itself changed. Scores before and
// after are on different scales, so a move measured across this moment
// is mostly the formula and not the agent: every index jumped 6 to 12
// points in one hour. Views that compare against a point before it say
// so, or leave the comparison out. Update this when a scoring change
// ships (docs/scoring-v2-comparison.md, docs/fm-scoring-2026-12.md).
export const SCORING_CHANGED_AT = "2026-12-20T21:00:00Z";
export const SCORING_CHANGED_LABEL = "20 December 2026";

const WINDOW_DAYS: Record<string, number> = { "1h": 1 / 24, "1d": 1, "7d": 7, "30d": 30, "90d": 90 };

export function crossesScoringChange(window: string): boolean {
  const days = WINDOW_DAYS[window];
  if (days === undefined) return true; // "all"
  return Date.now() - days * 86_400_000 < new Date(SCORING_CHANGED_AT).getTime();
}
