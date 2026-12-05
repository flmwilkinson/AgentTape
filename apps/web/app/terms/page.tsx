import Link from "next/link";
import type { Metadata } from "next";
import { Bullets, H2, P, PolicyHeader } from "@/components/policy-prose";
import { CONTACT_EMAIL, SITE_OWNER } from "@/lib/site";

// Terms of use. Plain-language, and kept to what's true of the site:
// automatic scores from public data, no advice, ads served by Google,
// a free public API.

const LAST_UPDATED = "5 December 2026";

export const metadata: Metadata = {
  title: "Terms of use",
  description:
    "The terms for using AgentTape and its API: what the scores are and aren't, no financial advice, third-party names and links, advertising and fair use.",
  alternates: { canonical: "/terms" },
};

export default function TermsPage() {
  return (
    <article className="container py-12 md:py-16 max-w-3xl">
      <PolicyHeader kicker={`Terms · last updated ${LAST_UPDATED}`} title="Terms of use">
        These terms cover your use of agenttape.com and its public API. By
        using the site you agree to them. AgentTape is run by {SITE_OWNER}.
      </PolicyHeader>

      <H2>What AgentTape is</H2>
      <P>
        AgentTape is a free, informational index of AI agents and foundation
        models. Every score is calculated automatically from public data,
        such as GitHub activity, package downloads, model usage and benchmark
        results, using the published{" "}
        <Link href="/methodology" className="underline underline-offset-2">
          methodology
        </Link>
        . Scores describe public activity and results. They aren&apos;t
        reviews, endorsements or recommendations, and nobody pays to be
        listed or ranked.
      </P>

      <H2>Not advice</H2>
      <P>
        Nothing on AgentTape is financial, investment, legal or other
        professional advice. The stock-market styling is a presentation
        choice: AgentScore isn&apos;t a price, and agents and models
        aren&apos;t securities.
      </P>

      <H2>Accuracy</H2>
      <P>
        Data is collected automatically and can be incomplete, out of date or
        wrong. The site is provided &ldquo;as is&rdquo;, without warranties,
        and to the extent the law allows we aren&apos;t liable for decisions
        made using it. Before relying on an agent or model, check its own
        documentation, licence and security record. If you spot a mistake,
        please{" "}
        <Link href="/contact" className="underline underline-offset-2">
          let us know
        </Link>
        .
      </P>

      <H2>Third-party names and links</H2>
      <P>
        Agent and model names, logos and trademarks belong to their owners.
        Being listed doesn&apos;t mean AgentTape is affiliated with a project,
        or that the project endorses AgentTape. Pages link to GitHub, Hugging
        Face, package registries and other sites, whose own terms apply once
        you leave.
      </P>

      <H2>Advertising</H2>
      <P>
        The site shows ads served by Google AdSense. Google chooses the ads;
        an ad isn&apos;t an endorsement by AgentTape, and advertising has no
        effect on scores or rankings. How ads use cookies is explained in the{" "}
        <Link href="/privacy" className="underline underline-offset-2">
          privacy policy
        </Link>
        .
      </P>

      <H2>Using the site and the API</H2>
      <P>You&apos;re welcome to use AgentTape, including the public API. Please:</P>
      <Bullets>
        <li>
          keep automated access moderate and within the API&apos;s rate
          limits, so the service stays fast for everyone;
        </li>
        <li>don&apos;t try to break, overload or get around the site&apos;s security;</li>
        <li>
          link back to the relevant AgentTape page when you republish scores,
          rankings or charts.
        </li>
      </Bullets>
      <P>
        We may limit or block access that harms the service.
      </P>

      <H2>Projects listed on AgentTape</H2>
      <P>
        If you maintain a listed project and something about it is wrong, or
        you&apos;d like it removed, email{" "}
        <a href={`mailto:${CONTACT_EMAIL}`} className="underline underline-offset-2">
          {CONTACT_EMAIL}
        </a>
        .
      </P>

      <H2>Changes</H2>
      <P>
        We may update these terms. The date at the top shows when they last
        changed.
      </P>

      <H2>Contact</H2>
      <P>
        Questions about these terms:{" "}
        <a href={`mailto:${CONTACT_EMAIL}`} className="underline underline-offset-2">
          {CONTACT_EMAIL}
        </a>
        .
      </P>
    </article>
  );
}
