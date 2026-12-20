import type { AgentSummary, ScoreEnvelope } from "@/lib/api-client";
import { isPlaceholderDescription } from "@/lib/format";

// Which agent pages we ask search engines to index.
//
// Agent pages are generated from data, thousands of them, and Google's
// AdSense and search policies treat automatically generated pages with
// little on them as low-value content. In Dec 2026, 3,201 agent pages
// were indexed (99% of the sitemap), most of them small repos whose
// page was one GitHub sentence plus near-default scores. Only pages
// with enough data to be worth landing on are indexed now. The others
// stay up and linked for visitors, with noindex and out of the sitemap;
// they come back on their own as their scores rise.
//
// The same rule drives the page's robots tag (app/agents/[slug]) and
// the sitemap (app/sitemap.ts), so the two always agree.

type IndexCandidate = Pick<
  AgentSummary,
  "slug" | "name" | "description" | "entity_kind" | "facts" | "score"
>;

// Adult-themed agents (NSFW image tools, "uncensored" model fine-tunes).
// Google's publisher policies restrict or prohibit sexual content, and a
// page about an NSFW tool can count against the whole site in an AdSense
// review, so these are never indexed. "uncensored" is included as a
// precaution: those fine-tunes are mostly marketed for unfiltered output.
const ADULT_THEMED =
  /\b(nsfw|porn\w*|hentai|nude|nudity|erotic\w*|sexual\w*|onlyfans|xxx|deepnude|undress\w*|uncensored)\b/i;
export function isAdultThemed(
  a: Pick<AgentSummary, "slug" | "name" | "description">,
): boolean {
  return ADULT_THEMED.test(`${a.slug.replace(/-/g, " ")} ${a.name} ${a.description ?? ""}`);
}

// AI jailbreak tools and "abliterated" models (fine-tunes with refusals
// removed). Google's publisher policies are wary of content about getting
// around safety protections, so these are never indexed either. Red-team
// and security-research tools are caught too, on purpose: "built for
// red-team testing" is the stock disclaimer on jailbreak-prompt repos, so
// it can't be used to tell them apart. Phone jailbreaks (iOS tweaks,
// iPhone automation) aren't about AI safety and stay indexable.
const SAFETY_BYPASS = /\b(jail\s?break\w*|abliterat\w*)\b/i;
const DEVICE_JAILBREAK = /\b(ios|iphone|ipad)\b/i;
export function isSafetyBypassTool(
  a: Pick<AgentSummary, "slug" | "name" | "description">,
): boolean {
  const text = `${a.slug.replace(/-/g, " ")} ${a.name} ${a.description ?? ""}`;
  return SAFETY_BYPASS.test(text) && !DEVICE_JAILBREAK.test(text);
}

// Minimum AgentScore to be indexed. Since the December 2026 scoring
// change an unmeasured pillar counts at 0.75 x the kind's median
// instead of zero, so scores sit higher than before. Applications
// below 29 (about 1,000 of 2,900 pass, the same count as the old bar
// of 25) are mostly repos with under ~100 stars and flat momentum.
// Foundation-model pages carry a facts table (pricing, context,
// benchmarks), so the bar is lower; below 30 they're mostly retired or
// obscure models with little traffic.
const MIN_SCORE_APPLICATION = 29;
const MIN_SCORE_FOUNDATION_MODEL = 30;

// Has the scorer got real data for this agent at all: an adoption
// reading or a momentum value? Without either, the page is only the
// repo's blurb, near-zero scores and empty placeholders.
export function agentHasRealSignals(
  score: ScoreEnvelope | null | undefined,
): boolean {
  return !!score && ((score.adoption ?? 0) > 0 || score.momentum != null);
}

// OpenRouter lists some models several times: a "(free)" tier, a
// "(batch)" tier, a "(Fast)" routing tier. When the main model has its
// own page these are near-duplicates of it. Returns the main model's
// slug, or null if this isn't such a variant.
//
// Keyed on the bracketed name suffix, not the slug alone: "xAI: Grok 4
// Fast" is a distinct model, "Anthropic: Claude Opus 4.6 (Fast)" is a
// faster route to Opus 4.6. Some models only exist as "(free)"; those
// have no main page and stay indexable (see agentIsIndexable).
export function variantBaseSlug(
  a: Pick<AgentSummary, "slug" | "name" | "entity_kind">,
): string | null {
  if (a.entity_kind !== "foundation_model") return null;
  const m = /\((free|batch|fast)\)\s*$/i.exec(a.name);
  if (!m) return null;
  const suffix = `-${m[1].toLowerCase()}`;
  return a.slug.endsWith(suffix) ? a.slug.slice(0, -suffix.length) : null;
}

// "…-latest" models (OpenRouter ids starting with "~") are aliases
// that always point at the newest model in a family, so their page
// duplicates whichever model that currently is.
export function isModelAlias(
  a: Pick<AgentSummary, "slug" | "entity_kind" | "facts">,
): boolean {
  if (a.entity_kind !== "foundation_model") return false;
  const id = a.facts?.openrouter_id;
  return a.slug.endsWith("-latest") || (typeof id === "string" && id.startsWith("~"));
}

// The full rule. `hasPage` says whether a slug is an admitted agent;
// it's only consulted for variants (see variantBaseSlug).
export function agentIsIndexable(
  a: IndexCandidate,
  hasPage: (slug: string) => boolean,
): boolean {
  if (!agentHasRealSignals(a.score)) return false;
  // Only a placeholder blurb: the page has nothing written about it.
  if (isPlaceholderDescription(a.description)) return false;
  if (isAdultThemed(a)) return false;
  if (isSafetyBypassTool(a)) return false;
  const min =
    a.entity_kind === "foundation_model"
      ? MIN_SCORE_FOUNDATION_MODEL
      : MIN_SCORE_APPLICATION;
  if ((a.score?.agent_score ?? 0) < min) return false;
  if (isModelAlias(a)) return false;
  const base = variantBaseSlug(a);
  if (base && hasPage(base)) return false;
  return true;
}
