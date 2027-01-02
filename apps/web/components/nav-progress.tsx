"use client";

import { useEffect } from "react";
import { usePathname } from "next/navigation";

// A thin line across the top from clicking a link until the new page
// shows. Next keeps the old page up while it prepares the next one, so
// without this a slow click looks like a click that didn't work.
//
// It sets an attribute rather than React state: a state update here
// would interrupt the page being prepared. The line is a CSS transform
// animation (globals.css), so it keeps moving while the page is busy.

const ATTR = "data-navigating";

export function NavProgress() {
  const pathname = usePathname();

  useEffect(() => {
    document.documentElement.removeAttribute(ATTR);
  }, [pathname]);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    function onClick(e: MouseEvent) {
      if (e.defaultPrevented || e.button !== 0) return;
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const link = (e.target as Element | null)?.closest?.("a");
      if (!link || link.target || link.hasAttribute("download")) return;
      const url = new URL(link.href, location.href);
      if (url.origin !== location.origin || url.pathname === location.pathname) return;
      document.documentElement.setAttribute(ATTR, "");
      // In case the page never arrives (offline, say).
      clearTimeout(timer);
      timer = setTimeout(() => document.documentElement.removeAttribute(ATTR), 15_000);
    }
    // Capture: next/link calls preventDefault on the way up.
    document.addEventListener("click", onClick, { capture: true });
    return () => {
      clearTimeout(timer);
      document.removeEventListener("click", onClick, { capture: true });
    };
  }, []);

  return <div aria-hidden className="nav-progress" />;
}
