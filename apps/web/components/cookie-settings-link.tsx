"use client";

import { useEffect, useState } from "react";

// "Privacy & cookie settings": reopens Google's consent message (set up
// in AdSense under Privacy & messaging) so a visitor can change their
// choice, as the privacy policy promises.
//
// Shown only where a consent message applies: Google's consent tool
// implements the IAB TCF API, whose gdprApplies is true for UK, EEA and
// Swiss visitors. Elsewhere there's no message to reopen, so a link
// would do nothing.

type TcfData = { gdprApplies?: boolean; listenerId?: number } | null;
type TcfApi = (
  command: string,
  version: number,
  callback: (data: TcfData, success: boolean) => void,
  parameter?: unknown,
) => void;
type GoogleFc = {
  callbackQueue?: Array<() => void>;
  showRevocationMessage?: () => void;
};
type ConsentWindow = Window & { __tcfapi?: TcfApi; googlefc?: GoogleFc };

export function CookieSettingsLink({ className }: { className?: string }) {
  const [applies, setApplies] = useState(false);

  useEffect(() => {
    const w = window as ConsentWindow;
    let cancelled = false;
    let tries = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    // The consent tool loads after the AdSense script, so wait for its
    // API for up to ~10s.
    const check = () => {
      if (cancelled) return;
      if (typeof w.__tcfapi !== "function") {
        if (++tries < 20) timer = setTimeout(check, 500);
        return;
      }
      w.__tcfapi("addEventListener", 2, (data, success) => {
        if (!success || !data) return;
        if (!cancelled) setApplies(data.gdprApplies === true);
        if (data.listenerId != null) {
          w.__tcfapi?.("removeEventListener", 2, () => {}, data.listenerId);
        }
      });
    };
    check();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, []);

  if (!applies) return null;

  return (
    <button
      type="button"
      className={className}
      onClick={() => {
        // Queue the call so it runs once Google's script is ready
        // (immediately, if it already is).
        const w = window as ConsentWindow;
        w.googlefc = w.googlefc || {};
        w.googlefc.callbackQueue = w.googlefc.callbackQueue || [];
        w.googlefc.callbackQueue.push(() => w.googlefc?.showRevocationMessage?.());
      }}
    >
      Privacy &amp; cookie settings
    </button>
  );
}
