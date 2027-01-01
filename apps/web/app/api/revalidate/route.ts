import { createHash, timingSafeEqual } from "node:crypto";

import { revalidatePath } from "next/cache";

// Called by the scoring service after each hourly database window, once
// the API is serving the new data. Marks every cached page stale, so
// each one is rebuilt on its next visit and pages nobody opens cost
// nothing. The `revalidate` timers on the pages are only the fallback
// for a missed call.
//
// Needs REVALIDATE_SECRET here, and the same value as
// SITE_REVALIDATE_SECRET on the server.
export const dynamic = "force-dynamic";

function matches(given: string, secret: string): boolean {
  const digest = (s: string) => createHash("sha256").update(s).digest();
  return timingSafeEqual(digest(given), digest(secret));
}

export async function POST(request: Request): Promise<Response> {
  const secret = process.env.REVALIDATE_SECRET;
  if (!secret) return Response.json({ error: "not configured" }, { status: 503 });
  const given = request.headers.get("authorization")?.replace(/^Bearer /, "") ?? "";
  if (!matches(given, secret)) {
    return Response.json({ error: "unauthorized" }, { status: 401 });
  }
  revalidatePath("/", "layout");
  return Response.json({ revalidated: true });
}
