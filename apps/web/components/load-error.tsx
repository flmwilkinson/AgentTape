"use client";

// Shown when a request failed, as opposed to one that came back empty.
// Pages used to render "No matches" / "No sectors yet" for both, so a
// slow API looked like missing data until the reader refreshed.
export function LoadError({
  onRetry,
  retrying = false,
}: {
  onRetry: () => void;
  retrying?: boolean;
}) {
  return (
    <div role="alert" className="px-4 py-6 text-center text-sm text-muted-foreground">
      This didn&apos;t load.{" "}
      <button
        type="button"
        onClick={onRetry}
        disabled={retrying}
        className="font-medium text-primary hover:underline disabled:opacity-60"
      >
        {retrying ? "Trying again…" : "Try again"}
      </button>
    </div>
  );
}
