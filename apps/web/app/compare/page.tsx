import { Suspense } from "react";
import type { Metadata } from "next";
import { CompareBoard } from "@/components/compare-board";

// The board reads its choices from the URL, so it can only draw in the
// browser. The heading and introduction are here so the page says what it
// is without JavaScript, which is all some search and AI crawlers read.

export const metadata: Metadata = {
  title: "Compare AI agents and models side by side",
  description:
    "Put up to five AI agents or models next to each other: AgentScore over 30 days, adoption, quality, momentum and community, and the numbers behind each.",
  alternates: { canonical: "/compare" },
};

export default function ComparePage() {
  return (
    <div className="container py-8 md:py-12 space-y-8">
      <header>
        <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
          Compare
        </div>
        <h1 className="editorial mt-2 text-3xl font-semibold leading-tight md:text-4xl">
          Compare AI agents and models
        </h1>
        <p className="mt-2 max-w-prose text-sm text-muted-foreground">
          Put up to five side by side. You&apos;ll see each one&apos;s
          AgentScore over the last 30 days, what it scores for adoption,
          quality, momentum and community, and the numbers behind them, such
          as installs, GitHub stars and benchmark results. The page address
          keeps your choice, so you can share it.
        </p>
      </header>
      <Suspense fallback={<div className="h-10 max-w-xl animate-pulse rounded-md bg-muted" />}>
        <CompareBoard />
      </Suspense>
    </div>
  );
}
