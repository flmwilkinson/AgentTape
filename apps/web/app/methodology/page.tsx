import { execSync } from "node:child_process";
import path from "node:path";
import Link from "next/link";

export const metadata = {
  title: "Methodology",
  alternates: { canonical: "/methodology" },
  description:
    "How AgentTape finds, scores and ranks AI agents and models: what goes into the score, the exact formulas, and what the score can't tell you.",
};

// Resolve the methodology page's last commit timestamp at build time.
// `git log -1 --format=%cI` gives an ISO-8601 string. We try git
// because file mtime on Vercel is the build time, not the meaningful
// "when was this rule last changed" answer.
function lastRevisedISO(): string | null {
  try {
    const here = path.dirname(__filename);
    const stdout = execSync('git log -1 --format=%cI -- "page.tsx"', {
      cwd: here,
      encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
    }).trim();
    return stdout || null;
  } catch {
    return null;
  }
}

const LAST_REVISED = lastRevisedISO();

// Everything on this page describes apps/scoring/src/scoring/compute.py
// and config.py. Change them together. Say what the scorer does now;
// what it used to do belongs in the changelog.
const PILLARS: {
  name: string;
  question: string;
  model: string | null;
  modelWeight: string;
  agent: string | null;
  agentWeight: string;
}[] = [
  {
    name: "Quality",
    question: "How good is it?",
    modelWeight: "45%",
    model:
      "Benchmark results: Artificial Analysis, LMArena, SWE-bench, MMLU-Pro, Open LLM Leaderboard and others.",
    agentWeight: "20%",
    agent:
      "Agent benchmark results where they exist, plus how fast maintainers answer issues and how many they close.",
  },
  {
    name: "Adoption",
    question: "Do people use it?",
    modelWeight: "20%",
    model:
      "OpenRouter token traffic (40%, counted only when it raises the score), GitHub repos that name the model (25%), Hugging Face downloads (15%), mentions in news, Hacker News, Bluesky and GitHub (20%).",
    agentWeight: "40%",
    agent:
      "Installs from PyPI, npm, crates.io, Docker or Hugging Face (45%), mentions (25%), GitHub stars (20%), a listing in the MCP registry (10%). OpenRouter token traffic is added when it raises the score.",
  },
  {
    name: "Community",
    question: "Do people invest in it?",
    modelWeight: "15%",
    model:
      "Blind votes cast on LMArena (half), and fine-tunes, likes and contributors for open models (half).",
    agentWeight: "30%",
    agent:
      "GitHub contributors and forks, Hacker News points, Bluesky mentions, Hugging Face likes, Discord members.",
  },
  {
    name: "Efficiency",
    question: "Is it good value?",
    modelWeight: "10%",
    model: "Price against the cheapest equally good model (70%) and output speed (30%).",
    agentWeight: "–",
    agent: null,
  },
  {
    name: "Momentum",
    question: "Is it growing?",
    modelWeight: "10%",
    model: "Seven-day change in downloads and mentions, plus Google Trends.",
    agentWeight: "10%",
    agent:
      "Seven-day change in stars, installs, citations and mentions, plus releases and Google Trends.",
  },
];

const CONTENTS: [string, string][] = [
  ["score", "What goes into the score"],
  ["missing", "When data is missing"],
  ["formulas", "The formulas"],
  ["limits", "What the score can't tell you"],
  ["discovery", "How things get listed"],
  ["manipulation", "Fake stars and other gaming"],
  ["indexes", "Indexes"],
  ["check", "Check our work"],
];

export default function MethodologyPage() {
  return (
    <article className="container max-w-3xl py-12 md:py-16">
      <h1 className="editorial text-4xl font-semibold leading-[1.05] md:text-5xl">
        How the score works
      </h1>
      <p className="editorial mt-5 text-lg leading-relaxed text-muted-foreground md:text-xl">
        Every AI agent and model on AgentTape gets an AgentScore from 0 to
        100. It is a weighted average of public measurements, worked out by
        code anyone can read. No person picks or adjusts a score, and nobody
        can pay for one.
      </p>

      <nav aria-label="Contents" className="mt-8 border-y border-border py-4">
        <ul className="grid gap-x-6 gap-y-1.5 text-sm sm:grid-cols-2">
          {CONTENTS.map(([anchor, label]) => (
            <li key={anchor}>
              <a href={`#${anchor}`} className="text-primary hover:underline">
                {label}
              </a>
            </li>
          ))}
        </ul>
      </nav>

      <section className="editorial mt-4 space-y-5 text-base leading-relaxed text-foreground/90 md:text-lg">
        <H2 id="score">What goes into the score</H2>
        <p>
          Models and agents are judged on different things, so a 70 for a model
          and a 70 for an agent don&apos;t mean the same. Compare models with
          models and agents with agents.
        </p>
        <div className="overflow-x-auto rounded-md border border-border bg-card font-sans">
          <table className="w-full min-w-[600px] text-sm">
            <thead>
              <tr className="border-b border-border text-left text-xs text-muted-foreground">
                <th className="px-4 py-2 font-medium">Pillar</th>
                <th className="px-4 py-2 font-medium">Models</th>
                <th className="px-4 py-2 font-medium">Agents</th>
              </tr>
            </thead>
            <tbody>
              {PILLARS.map((p) => (
                <tr key={p.name} className="border-b border-border align-top last:border-b-0">
                  <td className="w-36 px-4 py-3">
                    <div className="font-semibold text-foreground">{p.name}</div>
                    <div className="text-xs text-muted-foreground">{p.question}</div>
                  </td>
                  <PillarCell weight={p.modelWeight} text={p.model} />
                  <PillarCell weight={p.agentWeight} text={p.agent} />
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p>
          Every score is recalculated every 15 minutes between 07:00 and 23:00
          UTC, and every hour overnight. GitHub stars and model prices are
          collected every 15 minutes, Hacker News mentions every 30, and
          downloads and Bluesky mentions every hour. Benchmarks and token
          traffic are collected once a day. Score charts keep at most about
          one point an hour. If hosting costs run ahead of the month&apos;s
          budget, updates slow to hourly, or to every three hours, until
          they&apos;re back on track.
        </p>

        <H2 id="missing">When data is missing</H2>
        <p>
          Most agents have no benchmark results, and new models have no track
          record. A pillar with no data shows as <strong>Unrated</strong> and
          counts at three quarters of the typical (median) score for that
          pillar. Counting it as zero would punish anything new; counting it as
          average would reward having no data.
        </p>
        <p>
          Closed-source agents are the exception. They have no repository, so
          there are no stars, contributors or issue times to read, and that
          says nothing about how good they are. For them, a pillar we
          can&apos;t measure counts as the full median. If the only signs of
          use we can see are weak ones, the rest of Adoption is filled in at the
          median too.
        </p>
        <p>
          OpenRouter publishes traffic only for its busiest models and apps, and
          many products never send traffic through it. So traffic can raise an
          Adoption score and can&apos;t lower one. A product with none is scored
          on everything else.
        </p>

        <H2 id="formulas">The formulas</H2>
        <H3>Counts, such as stars and downloads</H3>
        <Formula>{`score = min(100, 50 × log₁₀(count + 1) / log₁₀(anchor + 1))`}</Formula>
        <p>
          Each count has an anchor, the value that scores 50. For GitHub stars
          it is 1,000. The scale is logarithmic, so 100,000 stars scores 83,
          not a hundred times more than 1,000.
        </p>
        <H3>Model quality</H3>
        <p>
          For each benchmark, we take the share of other models it beats. Quality is the
          average of those percentiles. Beating strong models on a hard test
          counts for more than a high mark on a test everyone passes. A model
          needs three benchmarks for a full rating; each one short of three
          counts as an average result, so one lucky score can&apos;t top the
          board.
        </p>
        <H3>Value for money</H3>
        <Formula>{`value = clamp(100 + 50 × log₁₀(P* / P), 0, 100)
P  = this model's price
P* = the cheapest price among models of equal or better Quality (within 2 points)`}</Formula>
        <p>
          If nothing as good costs less, the model scores 100. If an equally
          good model costs a tenth as much, it scores 50. Price is the cost of
          completing a benchmark task where{" "}
          <Ext href="https://artificialanalysis.ai/methodology/intelligence-benchmarking">
            Artificial Analysis
          </Ext>{" "}
          measures it, because a model that is cheap per token can still be
          expensive if it thinks for longer. Otherwise it is the OpenRouter
          price per token, blended as 7 parts cached input, 2 parts input and 1
          part output, which is roughly how agents use models.
        </p>
        <H3>Momentum</H3>
        <Formula>{`score = clamp(50 + 50 × (now − week ago) / week ago, 0, 100)`}</Formula>
        <p>
          No change scores 50, doubling in a week scores 100 and halving scores
          25. Something we first measured less than a week ago scores 60.
        </p>

        <H2 id="limits">What the score can&apos;t tell you</H2>
        <ul className="list-disc space-y-2 pl-6">
          <li>
            <strong>Whether it suits your job.</strong> Benchmarks and
            popularity are averages. Try the top few on your own work.
          </li>
          <li>
            <strong>Private usage.</strong> OpenRouter traffic is a sample. Calls
            made directly to OpenAI, Anthropic or Google don&apos;t show up, and
            neither do agents used inside companies.
          </li>
          <li>
            <strong>Quality of most agents.</strong> Few agents are ever
            benchmarked, so agent rankings lean on use and community.
          </li>
          <li>
            <strong>Small differences.</strong> A gap of a point or two is
            noise. The weights are our judgement, and other reasonable weights
            would reorder close neighbours.
          </li>
        </ul>

        <H2 id="discovery">How things get listed</H2>
        <p>
          Once a day software reads every GitHub project with 500 or more stars
          that mentions agents, assistants or MCP. Every half hour it looks for
          new ones that people have started to use. It also watches npm, PyPI,
          arXiv, Hacker News and MCP registries, and reads the OpenRouter
          catalogue for models.
        </p>
        <p>
          Each project is then judged on how it describes itself, including its
          readme if the short description isn&apos;t enough. We list three
          things: agents, frameworks for building agents, and MCP servers. We
          leave out reading lists, courses, prompt and skill packs, benchmarks,
          model files, tools made for agents to use, copies of other projects
          and archived projects.
        </p>
        <p>
          It also needs at least 10 stars. A project with plenty of stars and
          almost no forks waits, and so does a new one that shares its name with
          a well-known agent, because fake copies of popular agents look like
          that.
        </p>
        <p>
          To catch what the software misses, we check well-known projects by hand
          and compare our list with the apps that send the most traffic through
          OpenRouter. Popular projects the software can&apos;t place go to a
          person. Being listed doesn&apos;t mean we recommend something.
        </p>
        <p>
          Closed-source products such as Devin and GitHub Copilot have no public
          code to find, so we add those by hand.
        </p>

        <H2 id="manipulation">Fake stars and other gaming</H2>
        <p>Three patterns take a signal out of the score while they last:</p>
        <ul className="list-disc space-y-2 pl-6">
          <li>stars jump tenfold in a day with very few contributors;</li>
          <li>Hugging Face downloads surge with no activity on GitHub;</li>
          <li>
            a burst of Hacker News posts that looks coordinated (agents only,
            since real model launches look the same).
          </li>
        </ul>
        <p>
          The agent&apos;s page shows the flag and the reason. A flag is a
          warning, not a verdict, and expires 14 days after it last triggered.
        </p>

        <H2 id="indexes">Indexes</H2>
        <p>
          An index is the plain average score of a fixed group, re-picked every
          Monday at 03:00 UTC. <strong>TAPE-100</strong> is the top 100 agents
          and <strong>FM-50</strong> the top 50 models. <strong>CODE-25</strong>
          , <strong>WEB-25</strong>, <strong>MCP-25</strong> and{" "}
          <strong>OSS-50</strong> cover coding agents, browser agents, MCP
          servers and open-source agents. Every change of members is logged on{" "}
          <Link href="/indexes" className="text-primary hover:underline">
            the index&apos;s page
          </Link>
          .
        </p>

        <H2 id="check">Check our work</H2>
        <p>
          Every agent and model page has a CSV of the raw measurements. The{" "}
          <Ext href="https://github.com/flmwilkinson/AgentTape/blob/main/apps/scoring/src/scoring/compute.py">
            scoring code
          </Ext>{" "}
          is open, including every anchor and weight, and the{" "}
          <Link href="/methodology/changelog" className="text-primary hover:underline">
            changelog
          </Link>{" "}
          lists each change to it. If something looks wrong,{" "}
          <Ext href="https://github.com/flmwilkinson/AgentTape/issues">tell us</Ext>.
        </p>
      </section>

      {LAST_REVISED && (
        <p className="mt-12 border-t border-border pt-6 text-xs text-muted-foreground">
          Last revised{" "}
          <time dateTime={LAST_REVISED}>
            {new Date(LAST_REVISED).toLocaleDateString("en-GB", {
              day: "numeric",
              month: "long",
              year: "numeric",
            })}
          </time>
          .
        </p>
      )}
    </article>
  );
}

function PillarCell({ weight, text }: { weight: string; text: string | null }) {
  return (
    <td className="px-4 py-3">
      <div className="num font-semibold text-foreground">{weight}</div>
      <div className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
        {text ?? "Not scored: an agent's cost depends on the model you run it with."}
      </div>
    </td>
  );
}

function Formula({ children }: { children: string }) {
  return (
    <pre className="overflow-x-auto rounded-md border border-border bg-card p-4 font-mono text-xs leading-relaxed md:text-sm">
      {children}
    </pre>
  );
}

function Ext({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <a href={href} className="text-primary hover:underline">
      {children}
    </a>
  );
}

function H2({ id, children }: { id: string; children: React.ReactNode }) {
  return (
    <h2
      id={id}
      className="scroll-mt-24 pt-8 text-2xl font-semibold leading-snug text-foreground md:text-3xl"
    >
      {children}
    </h2>
  );
}

function H3({ children }: { children: React.ReactNode }) {
  return (
    <h3 className="pt-2 text-lg font-semibold leading-snug text-foreground md:text-xl">
      {children}
    </h3>
  );
}
