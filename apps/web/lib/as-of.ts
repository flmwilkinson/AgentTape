import { api } from "@/lib/api-client";

// When the scores on the site were last refreshed, for "as of" lines and
// structured data. It comes from the API, not the clock: if the hourly
// refresh stops, the date has to stop with it. null when unknown.
export async function scoresAsOf(): Promise<string | null> {
  try {
    return (await api.ready()).built_at ?? null;
  } catch {
    return null;
  }
}

/** "January 2, 2027". In UTC, so server and browser agree. */
export function formatDay(iso: string): string {
  return new Date(iso).toLocaleDateString("en-US", {
    year: "numeric",
    month: "long",
    day: "numeric",
    timeZone: "UTC",
  });
}
