// When the scoring formula itself changed. Scores before and after are
// on different scales, so a move measured across one of these moments is
// partly the formula and not the agent: in December 2026 every index
// jumped 6 to 12 points in one hour. Views that compare against a point
// before one say so, or leave the comparison out. Add a line here, and to
// "When the formula changed" on the methodology page, with each change.
const SCORING_CHANGES = [
  { at: "2026-12-20T21:00:00Z", label: "20 December 2026" },
  { at: "2027-01-01T17:00:00Z", label: "1 January 2027" },
  { at: "2027-01-02T21:00:00Z", label: "2 January 2027" },
];

const WINDOW_DAYS: Record<string, number> = { "1h": 1 / 24, "1d": 1, "7d": 7, "30d": 30, "90d": 90 };

/** Labels of the changes inside `window`, oldest first. */
export function scoringChangesIn(window: string): string[] {
  const days = WINDOW_DAYS[window] ?? Infinity; // "all"
  const from = Date.now() - days * 86_400_000;
  return SCORING_CHANGES.filter((c) => new Date(c.at).getTime() > from).map((c) => c.label);
}
