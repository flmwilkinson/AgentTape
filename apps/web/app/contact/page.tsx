import Link from "next/link";
import type { Metadata } from "next";
import { Bullets, Ext, H2, P, PolicyHeader } from "@/components/policy-prose";
import { CONTACT_EMAIL, CONTACT_URL, SITE_OWNER, SITE_OWNER_GITHUB, SUGGEST_URL } from "@/lib/site";

// Contact page. Reviewers (AdSense included) and readers look for an
// easy way to reach the person behind a site; GitHub Discussions alone
// needs a GitHub account.

export const metadata: Metadata = {
  title: "Contact",
  description:
    "How to reach AgentTape: corrections to an agent's page, adding or removing a project, press and advertising, and privacy questions.",
  alternates: { canonical: "/contact" },
};

const REPO = "https://github.com/flmwilkinson/AgentTape";

export default function ContactPage() {
  const mail = (
    <a
      href={`mailto:${CONTACT_EMAIL}`}
      className="text-primary underline-offset-2 hover:underline"
    >
      {CONTACT_EMAIL}
    </a>
  );
  return (
    <article className="container py-12 md:py-16 max-w-3xl">
      <PolicyHeader kicker="Contact" title="Get in touch">
        AgentTape is built and run by{" "}
        <Ext href={SITE_OWNER_GITHUB}>{SITE_OWNER}</Ext>. Email is the
        quickest way to reach a person.
      </PolicyHeader>

      <div className="mt-8 rounded-md border border-border bg-card px-5 py-4">
        <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
          Email
        </div>
        <div className="mt-1 text-lg font-medium">{mail}</div>
      </div>

      <H2>What to get in touch about</H2>
      <Bullets>
        <li>
          <strong>Corrections.</strong> A wrong link, licence, description or
          tag on an agent&apos;s page. Include the page&apos;s address so we
          can find it quickly. Scores themselves come from the published{" "}
          <Link href="/methodology" className="underline underline-offset-2">
            methodology
          </Link>
          , so we fix the inputs rather than edit a score by hand.
        </li>
        <li>
          <strong>Your project.</strong> If you maintain a listed agent or
          model and something about it is wrong, or you&apos;d like it
          removed, email us from an address connected to the project.
        </li>
        <li>
          <strong>Something we&apos;ve missed.</strong> Agents are found
          automatically, but tell us about one that isn&apos;t listed yet, by
          email or with the <Ext href={SUGGEST_URL}>form on GitHub</Ext>.
        </li>
        <li>
          <strong>Press, partnerships and advertising.</strong>
        </li>
        <li>
          <strong>Privacy.</strong> Questions about what the site stores; see
          the{" "}
          <Link href="/privacy" className="underline underline-offset-2">
            privacy policy
          </Link>{" "}
          first.
        </li>
      </Bullets>

      <H2>In public, on GitHub</H2>
      <P>
        AgentTape is built in the open. Feature ideas and general questions
        are welcome in{" "}
        <Ext href={CONTACT_URL}>GitHub Discussions</Ext>, and bugs in the{" "}
        <Ext href={`${REPO}/issues`}>issue tracker</Ext>.
      </P>
    </article>
  );
}
