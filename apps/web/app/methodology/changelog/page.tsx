import { execSync } from "node:child_process";
import path from "node:path";
import Link from "next/link";

export const metadata = {
  title: "Methodology changelog",
  alternates: { canonical: "/methodology/changelog" },
  description:
    "Every change to how AgentScore is computed, indexes are rebalanced, and signals are weighted. Sourced from git history.",
};

// Sourced live from git so this is impossible to fake. Each entry maps
// to a commit that touched a methodology-defining file: the scoring
// engine, the index catalog, the pillar weights config, or the public
// methodology page itself.

interface Entry {
  hash: string;
  isoDate: string;
  author: string;
  subject: string;
  url: string;
}

const TRACKED_PATHS = [
  "apps/scoring/src/scoring/compute.py",
  "apps/scoring/src/scoring/indexes.py",
  "apps/scoring/src/scoring/config.py",
  "apps/web/app/methodology",
];

function loadEntries(): Entry[] {
  // Walk the repo root from this file's location. The page is under
  // apps/web/app/methodology/changelog, so four ".." steps reach the
  // workspace root.
  const repoRoot = path.resolve(process.cwd(), "..", "..");
  try {
    const out = execSync(
      `git log --pretty=format:"%H|%ai|%an|%s" -- ${TRACKED_PATHS.join(" ")}`,
      { cwd: repoRoot, encoding: "utf8", maxBuffer: 4 * 1024 * 1024 },
    );
    const repoUrl = "https://github.com/flmwilkinson/AgentTape";
    return out
      .split("\n")
      .filter(Boolean)
      .map((line) => {
        const [hash, isoDate, author, ...rest] = line.split("|");
        return {
          hash,
          isoDate,
          author,
          subject: rest.join("|"),
          url: `${repoUrl}/commit/${hash}`,
        };
      });
  } catch {
    return [];
  }
}

export default function MethodologyChangelogPage() {
  const entries = loadEntries();
  return (
    <article className="container py-12 md:py-16 max-w-3xl">
      <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
        Methodology · changelog
      </div>
      <h1 className="editorial mt-3 text-3xl font-semibold leading-tight md:text-4xl">
        What changed, and when
      </h1>
      <section className="mt-8 max-w-2xl rounded-md border border-border bg-card p-5 text-sm leading-relaxed text-foreground/90">
        <h2 className="text-base font-semibold">
          End of December 2026: closed-source agents and traffic
        </h2>
        <ul className="mt-3 list-disc space-y-1.5 pl-5">
          <li>
            Closed-source agents such as Devin and GitHub Copilot are now listed.
            Anything we can&apos;t measure because their code is private counts
            as typical.
          </li>
          <li>
            Token traffic through OpenRouter now counts towards agent scores as
            well as model scores. It can raise a score and can&apos;t lower one.
          </li>
          <li>
            Traffic comes from OpenRouter&apos;s published datasets, which cover
            the 50 busiest models each day. It no longer feeds Momentum, because
            a model near 50th place would seem to surge or collapse.
          </li>
          <li>
            The whole ranking is now recalculated together every 15 minutes
            during the day (UTC) and hourly overnight. Before, scores were
            recalculated every hour, and some in between.
          </li>
        </ul>
      </section>
      <section className="mt-4 max-w-2xl rounded-md border border-border bg-card p-5 text-sm leading-relaxed text-foreground/90">
        <h2 className="text-base font-semibold">20 December 2026: new scoring formula</h2>
        <p className="mt-2 text-muted-foreground">
          Every score was recalculated at about 21:00 UTC, and most rose. The
          six indexes jumped by 6 to 12 points in an hour. That was the
          formula, not the market, so don&apos;t compare scores from before and
          after.
        </p>
        <ul className="mt-3 list-disc space-y-1.5 pl-5">
          <li>
            For models, Quality now counts for 45% (was 35%) and Efficiency for
            10% (was 20%). Cheap mid-tier models had been outranking better ones.
          </li>
          <li>
            Efficiency compares a model&apos;s price with the cheapest equally
            good model. It used to compare with a fixed price.
          </li>
          <li>
            Model Community scores now use LMArena votes and models built on
            open weights. Before, no model had any Community data.
          </li>
          <li>
            Missing data counts at three quarters of the typical score. It used
            to count as zero.
          </li>
          <li>
            Models with one or two benchmarks get partial credit for Quality.
            They used to be unrated.
          </li>
        </ul>
      </section>
      <h2 className="editorial mt-12 text-2xl font-semibold leading-tight">
        Every commit
      </h2>
      <p className="mt-4 max-w-2xl text-base text-muted-foreground">
        Every commit that touched the scoring code, the index rules or the
        methodology page, straight from the repository.
      </p>
      <p className="mt-2 text-sm text-muted-foreground">
        Read the live{" "}
        <Link href="/methodology" className="text-primary hover:underline">
          methodology page
        </Link>
        .
      </p>

      <ol className="mt-10 space-y-3">
        {entries.length === 0 && (
          <li className="rounded-md border border-dashed border-border bg-card px-4 py-6 text-sm text-muted-foreground">
            The commit list isn&apos;t available in this build. See the{" "}
            <a
              href="https://github.com/flmwilkinson/AgentTape/commits/main/apps/scoring"
              className="text-primary hover:underline"
            >
              history on GitHub
            </a>
            .
          </li>
        )}
        {entries.map((e) => (
          <li
            key={e.hash}
            className="rounded-md border border-border bg-card px-4 py-3"
          >
            <div className="flex flex-wrap items-baseline gap-3 text-xs text-muted-foreground">
              <a
                href={e.url}
                target="_blank"
                rel="noreferrer"
                className="font-mono text-primary hover:underline"
              >
                {e.hash.slice(0, 7)}
              </a>
              <span className="font-mono">
                {new Date(e.isoDate).toLocaleDateString(undefined, {
                  year: "numeric",
                  month: "short",
                  day: "numeric",
                })}
              </span>
              <span>·</span>
              <span>{e.author}</span>
            </div>
            <div className="mt-1 text-sm text-foreground/90">{e.subject}</div>
          </li>
        ))}
      </ol>
    </article>
  );
}
