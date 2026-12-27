"use client";

// "Updated 14:15 · next update 14:30", in the reader's own time zone.
//
// The site changes on a schedule (apps/ingestion update.py), so this says
// when, the way a delayed stock quote does. It asks the API rather than
// being rendered into the page, which would make every cached page
// different at every rebuild.

import { useEffect, useState } from "react";
import { api, type SiteStatus } from "@/lib/api-client";

const clock = (iso: string) =>
  new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

export function UpdateStatus({ className }: { className?: string }) {
  const [status, setStatus] = useState<SiteStatus | null>(null);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const check = async () => {
      const next = await api.status().catch(() => null);
      if (stopped) return;
      if (next) setStatus(next);
      // Look again two minutes after the next update is due, and never
      // more often than every five minutes.
      const due = next?.next_update_at ? new Date(next.next_update_at).getTime() : 0;
      timer = setTimeout(check, Math.max(due + 120_000 - Date.now(), 300_000));
    };
    void check();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, []);

  if (!status?.updated_at) return null;
  const upcoming =
    status.next_update_at && new Date(status.next_update_at).getTime() > Date.now();
  return (
    <span className={className}>
      Updated <span className="num">{clock(status.updated_at)}</span>
      {upcoming && (
        <>
          {" "}
          · next update <span className="num">{clock(status.next_update_at!)}</span>
        </>
      )}
    </span>
  );
}
