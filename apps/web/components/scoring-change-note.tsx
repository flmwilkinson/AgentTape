import Link from "next/link";
import { SCORING_CHANGED_LABEL, crossesScoringChange } from "@/lib/scoring-change";

// Renders only when `window` reaches back past the last formula change.
export function ScoringChangeNote({
  window,
  className = "",
}: {
  window: string;
  className?: string;
}) {
  if (!crossesScoringChange(window)) return null;
  return (
    <p className={`text-xs text-muted-foreground ${className}`} suppressHydrationWarning>
      The scoring formula changed on {SCORING_CHANGED_LABEL}, so moves over
      this window include a one-off jump.{" "}
      <Link href="/methodology/changelog" className="text-primary hover:underline">
        What changed
      </Link>
    </p>
  );
}
