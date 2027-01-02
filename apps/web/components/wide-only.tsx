"use client";

import { useSyncExternalStore } from "react";

// Long lists come in two layouts: a table on wide screens and cards on
// phones. CSS picks the right one, but hiding a layout doesn't make it
// free: the browser still built every row of it. On the 100-row pages
// that was half the work of opening the page.
//
// The server can't know the screen, so its HTML has both and CSS hides
// one. In the browser only the layout in use is built.

// Tailwind's md breakpoint.
const WIDE = "(min-width: 768px)";

function subscribe(onChange: () => void): () => void {
  const query = window.matchMedia(WIDE);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}

// null on the server and while its HTML is being taken over.
export function useIsWide(): boolean | null {
  return useSyncExternalStore<boolean | null>(
    subscribe,
    () => window.matchMedia(WIDE).matches,
    () => null,
  );
}

// The bordered box around a wide-screen table.
export function WideOnly({ children }: { children: React.ReactNode }) {
  if (useIsWide() === false) return null;
  return (
    <div className="hidden overflow-x-auto rounded-md border border-border bg-card md:block">
      {children}
    </div>
  );
}
