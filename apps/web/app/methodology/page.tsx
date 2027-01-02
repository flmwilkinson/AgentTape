import Link from "next/link";
import { SITE_OWNER, SITE_OWNER_GITHUB, SUGGEST_URL } from "@/lib/site";

export const metadata = {
  title: "Methodology",
  alternates: { canonical: "/methodology" },
  description:
    "What AgentTape is and how it scores AI agents and models: what is measured, the formulas, what the score leaves out, and who runs it.",
};

// Everything on this page describes apps/scoring/src/scoring/compute.py
// and config.py. Change them together. Say what the scorer does now;
// past versions belong in "When the formula changed".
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
      "Agent benchmark results where they exist, plus how fast maintainers answer issues and how many they close. A project with no new issues in a month has nothing to measure there, so that part is left out.",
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
  ["changes", "When the formula changed"],
  ["check", "Check our work"],
  ["who", "Who runs AgentTape"],
];

export default function MethodologyPage() {
  return (
    <article className="container max-w-3xl py-12 md:py-16">
      <h1 className="editorial text-4xl font-semibold leading-[1.05] md:text-5xl">
        How AgentTape works
      </h1>
      <p className="editorial mt-5 text-lg leading-relaxed text-muted-foreground md:text-xl">
        AgentTape is a live index of AI agents and models. Software finds them
        and updates their scores every hour. It&apos;s free, with no login.
      </p>
      <p className="editorial mt-4 text-lg leading-relaxed text-muted-foreground md:text-xl">
        Each one gets an AgentScore from 0 to 100: a weighted average of public
        measurements, calculated by open-source code. Nobody adjusts scores by
        hand, and they can&apos;t be bought.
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
          Stars, downloads, prices and mentions are collected hourly.
          Benchmarks, token traffic, trends, contributors and issue times are
          collected daily. Scores are recalculated every hour.
        </p>

        <H2 id="missing">When data is missing</H2>
        <p>
          Most agents have no benchmark results, and new models have no track
          record. A pillar with no data shows as <strong>Unrated</strong> and
          counts at three quarters of the typical (median) score for that
          pillar.
        </p>
        <p>
          Closed-source agents have no public repository, so there are no
          stars, contributors or issue times to read. For them, a pillar we
          can&apos;t measure counts as the full median. If we can only see minor
          signs of use, the rest of Adoption is filled in at the median too.
        </p>
        <p>
          OpenRouter publishes traffic only for its busiest models and apps, and
          many products never send traffic through it. So traffic can raise an
          Adoption score and can&apos;t lower one. A product with none is scored
          on everything else.
        </p>

        <H2 id="formulas">The formulas</H2>
        <p>
          Every metric gets a score out of 100. Open any row of the score
          breakdown on an agent&apos;s page to see them.
        </p>
        <H3>Counts, such as stars and downloads</H3>
        <Formula>{`score = min(100, 50 × log₁₀(count + 1) / log₁₀(anchor + 1))`}</Formula>
        <p>
          Each count has an anchor, the value that scores 50. For GitHub stars
          it is 1,000. The scale is logarithmic, so 100,000 stars scores 83,
          not a hundred times more than 1,000.
        </p>
        <H3>Model quality</H3>
        <p>
          For each benchmark, we take the share of other models it beats.
          Quality is the average of those percentiles. A model needs three
          benchmarks for a full rating, and each one missing counts as the
          50th percentile. The Artificial Analysis Intelligence Index is enough
          for a full rating by itself, because it combines many tests.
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
          OpenRouter. Being listed doesn&apos;t mean we recommend something.
        </p>
        <p>
          Closed-source products such as Devin have no public code to find. For
          those, software reads the homepages of popular AI websites every day.
          A site is listed when it is among the 200,000 most visited in the
          world, by the{" "}
          <Ext href="https://tranco-list.eu">Tranco ranking</Ext>, and plainly
          calls its product an AI agent. We add a few well-known ones by hand.
        </p>
        <p>
          Missed one, or got something wrong?{" "}
          <Ext href={SUGGEST_URL}>Suggest an addition or a fix</Ext>.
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
          The agent&apos;s page shows the flag and the reason. Flags expire 14
          days after they last triggered.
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

        <H2 id="changes">When the formula changed</H2>
        <p>
          A change moves every score at once, so don&apos;t compare scores from
          before and after one.
        </p>
        <H3>2 January 2027</H3>
        <ul className="list-disc space-y-2 pl-6">
          <li>
            Issue times and close rates now cover every agent with a GitHub
            project. Before, more than a third had never been measured and many
            readings were out of date.
          </li>
          <li>
            A project with no new issues in a month no longer gets an average
            mark for closing them. That metric shows as no data.
          </li>
          <li>
            Stack Overflow questions no longer count. Nearly every agent scored
            zero because it has no Stack Overflow tag.
          </li>
        </ul>
        <H3>1 January 2027</H3>
        <ul className="list-disc space-y-2 pl-6">
          <li>
            New models were marked down because few benchmarks had covered them
            yet. The Artificial Analysis index is now enough for a full Quality
            rating.
          </li>
          <li>
            We fixed an error that had stored some models&apos; prices as their
            scores on six benchmarks, including GPQA and AIME.
          </li>
          <li>
            OpenRouter traffic now counts for agents as well as models, and
            closed-source agents are scored as described above.
          </li>
        </ul>
        <H3>20 December 2026</H3>
        <ul className="list-disc space-y-2 pl-6">
          <li>
            For models, Quality went from 35% to 45% and Efficiency from 20% to
            10%.
          </li>
          <li>
            Efficiency now compares a model with the cheapest equally good one,
            not with a fixed price.
          </li>
          <li>Model Community scores now use LMArena votes and open-model builds.</li>
          <li>
            Missing data counts at three quarters of the median. It used to
            count as zero.
          </li>
          <li>The six indexes rose 6 to 12 points as a result.</li>
        </ul>

        <H2 id="check">Check our work</H2>
        <p>
          Every agent and model page has a CSV of the raw measurements. The{" "}
          <Ext href="https://github.com/flmwilkinson/AgentTape/blob/main/apps/scoring/src/scoring/compute.py">
            scoring code
          </Ext>{" "}
          is open, including every anchor and weight. If something looks wrong,{" "}
          <Ext href={SUGGEST_URL}>tell us</Ext>.
        </p>

        <H2 id="who">Who runs AgentTape</H2>
        <p>
          <Ext href={SITE_OWNER_GITHUB}>{SITE_OWNER}</Ext> builds and runs it,
          and writes the{" "}
          <Link href="/articles" className="text-primary hover:underline">
            articles
          </Link>
          . To ask something,{" "}
          <Link href="/contact" className="text-primary hover:underline">
            get in touch
          </Link>
          .
        </p>
      </section>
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
