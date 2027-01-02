import Link from "next/link";
import { scoringChangesIn } from "@/lib/scoring-change";

// Renders only when `window` reaches back past the last formula change.
export function ScoringChangeNote({
  window,
  className = "",
}: {
  window: string;
  className?: string;
}) {
  const changes = scoringChangesIn(window);
  if (changes.length === 0) return null;
  return (
    <p className={`text-xs text-muted-foreground ${className}`} suppressHydrationWarning>
      The scoring formula changed on {[changes.slice(0, -1).join(", "), changes.at(-1)].filter(Boolean).join(" and ")}, so moves over
      this window include a one-off jump.{" "}
      <Link href="/methodology#changes" className="text-primary hover:underline">
        What changed
      </Link>
    </p>
  );
}
