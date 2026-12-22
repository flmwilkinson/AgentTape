"use client";

import { cn } from "@/lib/utils";

// The pillars laid out horizontally as one stacked bar where each
// segment width is the pillar's *contribution* to the headline (its
// score * its weight). The widths sum to the headline visually, so the
// bar reads like a recipe.
//
// Quality is special: when null we render the slot as an "Unrated"
// hatch instead of a colored segment — the design rule "never 0".

// Pillar colours come from --pillar-* CSS tokens defined in globals.css
// so they stay in lock-step with the score-breakdown chart and the
// per-signal chart. If you change the tokens, every pillar surface
// updates automatically — never hardcode a pillar HSL.
type PillarKey = "adoption" | "quality" | "momentum" | "community" | "efficiency";

// Weights mirror apps/scoring/src/scoring/config.py (weight_app_*,
// weight_fm_*). Change them together.
const WEIGHTS: Record<"application" | "foundation_model", [PillarKey, number][]> = {
  application: [
    ["adoption", 0.4],
    ["community", 0.3],
    ["quality", 0.2],
    ["momentum", 0.1],
  ],
  foundation_model: [
    ["quality", 0.45],
    ["adoption", 0.2],
    ["community", 0.15],
    ["efficiency", 0.1],
    ["momentum", 0.1],
  ],
};

const LABELS: Record<PillarKey, string> = {
  adoption: "Adoption",
  quality: "Quality",
  momentum: "Momentum",
  community: "Community",
  efficiency: "Efficiency",
};

interface Score {
  adoption: number | null;
  quality: number | null;
  momentum: number | null;
  community: number | null;
  efficiency?: number | null;
}

interface PillarBarProps {
  score: Score;
  entityKind: string;
  // Compact: just the bar, no label legend (used in TickerCards).
  variant?: "compact" | "full";
  className?: string;
}

export function PillarBar({ score, entityKind, variant = "full", className }: PillarBarProps) {
  // Each segment width = (pillar value / 100) * weight, normalized so
  // the segments fill the bar at full pillar score.
  const weights =
    WEIGHTS[entityKind === "foundation_model" ? "foundation_model" : "application"];
  const segments = weights.map(([key, weight]) => {
    const v = score[key] ?? null;
    return {
      key,
      label: LABELS[key],
      weight,
      color: `hsl(var(--pillar-${key}))`,
      value: v,
      // Bar contribution: the pillar's weighted slice on the 0-100 scale,
      // already represented as a percentage of the bar's total width.
      width: v == null ? 0 : (v / 100) * weight * 100,
    };
  });

  const usedWeight = segments
    .filter((s) => s.value !== null)
    .reduce((acc, s) => acc + s.weight, 0);

  return (
    <div className={cn("space-y-2", className)}>
      <div className="relative h-2 w-full overflow-hidden rounded-full bg-muted">
        {segments.map((s, i) => {
          // Position each segment by accumulated offset so they render
          // side-by-side along the bar.
          const left = segments.slice(0, i).reduce((acc, prev) => acc + prev.width, 0);
          if (s.value === null) {
            // Unrated quality slot — diagonal hatch over the slot width
            // we'd give a perfect quality (so the row stays the same
            // shape across rated and unrated agents).
            const slotWidth = (1 / 100) * s.weight * 100 * 100;
            return (
              <div
                key={s.key}
                className="absolute inset-y-0"
                style={{
                  left: `${left}%`,
                  width: `${slotWidth}%`,
                  backgroundImage:
                    "repeating-linear-gradient(45deg, hsl(var(--muted-foreground) / 0.18) 0 4px, transparent 4px 8px)",
                }}
                title={`${s.label}: Unrated`}
              />
            );
          }
          return (
            <div
              key={s.key}
              className="absolute inset-y-0"
              style={{
                left: `${left}%`,
                width: `${s.width}%`,
                backgroundColor: s.color,
              }}
              title={`${s.label}: ${s.value.toFixed(1)}`}
            />
          );
        })}
      </div>

      {variant === "full" && (
        // 2-up on mobile, one row on >= sm. Four columns at 320px makes
        // "Momentum" + value collide into the next cell; two keep
        // each chip readable without truncation.
        <div
          className={cn(
            "grid grid-cols-2 gap-x-3 gap-y-1.5 text-[11px] text-muted-foreground sm:gap-2",
            segments.length === 5 ? "sm:grid-cols-5" : "sm:grid-cols-4",
          )}
        >
          {segments.map((s) => (
            <div key={s.key} className="flex items-center gap-1.5 min-w-0">
              <span
                className="block h-2 w-2 shrink-0 rounded-sm"
                style={{
                  backgroundColor: s.value === null ? "transparent" : s.color,
                  borderColor: s.color,
                  borderWidth: s.value === null ? 1 : 0,
                  borderStyle: "solid",
                }}
              />
              <span className="truncate uppercase tracking-wider">
                {s.label}
              </span>
              <span className="num ml-auto shrink-0 text-foreground">
                {s.value === null ? "—" : s.value.toFixed(1)}
              </span>
            </div>
          ))}
        </div>
      )}

      {variant === "full" && usedWeight < 1 && (
        <div className="text-[10px] uppercase tracking-wider text-muted-foreground">
          Unrated pillars count at 0.75 × the median
        </div>
      )}
    </div>
  );
}
