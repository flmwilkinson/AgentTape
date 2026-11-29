import Link from "next/link";
import type { Metadata } from "next";

// Privacy policy. Required by Google's publisher policies once AdSense
// is on the site (third-party ad cookies + how to opt out), and kept
// accurate to what the code actually stores. If you add a cookie, a
// localStorage key, an analytics tool or an ad partner, update the
// relevant section and LAST_UPDATED.

const LAST_UPDATED = "29 November 2026";
const CONTACT_URL = "https://github.com/flmwilkinson/AgentTape/discussions";

export const metadata: Metadata = {
  title: "Privacy policy",
  description:
    "What AgentTape stores, what it doesn't, how Google AdSense uses cookies on this site, and how to opt out.",
  alternates: { canonical: "/privacy" },
};

function H2({ children }: { children: React.ReactNode }) {
  return (
    <h2 className="editorial mt-10 text-xl font-semibold leading-snug">
      {children}
    </h2>
  );
}

function P({ children }: { children: React.ReactNode }) {
  return <p className="mt-3 text-sm leading-relaxed text-foreground/85">{children}</p>;
}

function Ext({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="underline underline-offset-2 hover:text-foreground"
    >
      {children}
    </a>
  );
}

function Code({ children }: { children: React.ReactNode }) {
  return (
    <code className="font-mono text-xs bg-muted px-1.5 py-0.5 rounded">
      {children}
    </code>
  );
}

export default function PrivacyPage() {
  return (
    <article className="container py-12 md:py-16 max-w-3xl">
      <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
        Privacy · last updated {LAST_UPDATED}
      </div>
      <h1 className="editorial mt-3 text-3xl font-semibold leading-tight md:text-4xl">
        Privacy policy
      </h1>
      <p className="mt-4 max-w-2xl text-base text-muted-foreground">
        AgentTape (agenttape.com) is a free, public index of AI agents and
        foundation models. There are no accounts and nothing to sign up for.
        This page explains the little we store, and how advertising on the
        site uses cookies.
      </p>

      <H2>What we don&apos;t collect</H2>
      <P>
        We never ask for your name, email address or any other contact
        details, and we don&apos;t sell personal information.
      </P>

      <H2>What&apos;s stored in your browser</H2>
      <ul className="mt-3 list-disc space-y-2 pl-5 text-sm leading-relaxed text-foreground/85">
        <li>
          <Code>agenttape_watch</Code> (cookie, 1 year): the agents you add
          to your <Link href="/watchlist" className="underline underline-offset-2">watchlist</Link>.
          It&apos;s sent to our server only so it can show your watchlist page,
          and is never used for tracking or ads.
        </li>
        <li>
          Local storage (stays on your device): your light/dark theme, the
          agents in your compare tray, and whether you&apos;ve dismissed the
          welcome banner.
        </li>
      </ul>
      <P>
        These are all set because you used a feature, and you can clear them
        at any time from your browser settings.
      </P>

      <H2>Analytics</H2>
      <P>
        We use Vercel Web Analytics to count page views and see aggregate
        figures such as which pages are popular, referring sites, country,
        and device or browser type. It doesn&apos;t use cookies, and it
        doesn&apos;t follow you across days or across other websites.
      </P>

      <H2>Advertising (Google AdSense)</H2>
      <P>
        AgentTape shows ads served by Google AdSense, which helps keep the
        site free.
      </P>
      <ul className="mt-3 list-disc space-y-2 pl-5 text-sm leading-relaxed text-foreground/85">
        <li>
          Third-party vendors, including Google, use cookies to serve ads based
          on your prior visits to this website or other websites.
        </li>
        <li>
          Google&apos;s use of advertising cookies enables it and its partners
          to serve ads to you based on your visits to this site and/or other
          sites on the internet.
        </li>
        <li>
          You can opt out of personalised advertising in{" "}
          <Ext href="https://www.google.com/settings/ads">Google&apos;s Ads Settings</Ext>.
          You can also opt out of some third-party vendors&apos; use of cookies
          for personalised advertising at{" "}
          <Ext href="https://www.aboutads.info/choices">aboutads.info</Ext>{" "}
          or, in Europe,{" "}
          <Ext href="https://www.youronlinechoices.eu">youronlinechoices.eu</Ext>.
        </li>
        <li>
          Read more in{" "}
          <Ext href="https://policies.google.com/technologies/partner-sites">
            how Google uses information from sites that use its services
          </Ext>
          .
        </li>
      </ul>
      <P>
        If you&apos;re in the UK, the European Economic Area or Switzerland,
        you&apos;ll be asked for your consent before personalised ads or
        advertising cookies are used, through Google&apos;s certified consent
        message. You can change your choice at any time from the privacy and
        cookie settings link shown on the site.
      </P>

      <H2>Server logs and hosting</H2>
      <P>
        Like any website, our hosting providers (Vercel for the website, plus
        the servers behind our API) process technical data such as IP
        address, browser type and the page requested, in order to deliver
        pages and keep the service secure. Searches you type are sent to our
        API to return results; they aren&apos;t linked to you. This data is
        kept only as long as needed for running and protecting the service.
      </P>

      <H2>Links to other sites</H2>
      <P>
        Agent pages link to GitHub, Hugging Face, package registries and
        other sites. Their own privacy policies apply once you leave
        AgentTape.
      </P>

      <H2>Children</H2>
      <P>
        AgentTape is aimed at a general and professional audience and
        isn&apos;t directed at children under 13.
      </P>

      <H2>Your rights</H2>
      <P>
        Depending on where you live (for example under UK or EU data
        protection law), you may have the right to access, correct or delete
        personal data about you, or to object to how it&apos;s used. Because
        we don&apos;t hold accounts or contact details, most of what&apos;s
        described here lives in your browser and you can delete it yourself.
        For anything else, get in touch below.
      </P>

      <H2>Changes</H2>
      <P>
        If what we store changes, we&apos;ll update this page and the date at
        the top.
      </P>

      <H2>Contact</H2>
      <P>
        Questions about this policy or your data:{" "}
        <Ext href={CONTACT_URL}>start a discussion on GitHub</Ext>.
      </P>
    </article>
  );
}
