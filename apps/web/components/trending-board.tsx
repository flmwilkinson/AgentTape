"use client";

import Link from "next/link";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, type Mover } from "@/lib/api-client";
import { formatScore } from "@/lib/format";
import { CompareTrayToggle } from "@/components/compare-tray";
import { Dropdown } from "@/components/dropdown";
import { LoadError } from "@/components/load-error";
import { MobileRankList, type MobileRankItem } from "@/components/mobile-rank-list";
import { MoverChip } from "@/components/mover-chip";
import { RankArrow } from "@/components/rank-arrow";
import { ScoringChangeNote } from "@/components/scoring-change-note";
import { TableSkeleton } from "@/components/skeleton";
import { ToggleGroup } from "@/components/toggle-group";
import { WatchToggle } from "@/components/watch-toggle";

// /trending — biggest movers over a window with three orthogonal
// filters (window / kind / capability or deployment). Tag filters
// are pushed to the API so the limit is applied AFTER the filter
// (otherwise the slice gets truncated to whatever happens to land
// in the top-N before tag matching).

const WINDOWS = ["1h", "1d", "7d", "30d"] as const;
const KINDS = [
  { v: "all", label: "All" },
  { v: "application", label: "Agents" },
  { v: "foundation_model", label: "Models" },
] as const;
// Default to "up" so the page leads with rises rather than the
// loudest absolute moves (which can be a 20-point crash). Users
// looking specifically for fallers can flip to "down".
const DIRECTIONS = [
  { v: "up", label: "Rising" },
  { v: "down", label: "Falling" },
  { v: "all", label: "Both" },
] as const;

const CAPABILITIES = [
  { v: "", label: "Any" },
  { v: "code-generation", label: "Code" },
  { v: "browsing", label: "Browser" },
  { v: "research", label: "Research" },
  { v: "rag", label: "RAG" },
  { v: "multi-agent", label: "Multi-agent" },
  { v: "automation", label: "Automation" },
  { v: "tool-use", label: "Tool use" },
  { v: "memory", label: "Memory" },
  { v: "vision", label: "Vision" },
  { v: "voice", label: "Voice" },
] as const;

const DEPLOYMENTS = [
  { v: "", label: "Any" },
  { v: "library", label: "Library" },
  { v: "cli", label: "CLI" },
  { v: "saas", label: "SaaS" },
  { v: "ide-plugin", label: "IDE plugin" },
  { v: "browser-extension", label: "Browser ext" },
  { v: "mcp-server", label: "MCP" },
] as const;

export function TrendingBoard({ initial }: { initial: Mover[] | null }) {
  const [window, setWindow] = useState<(typeof WINDOWS)[number]>("1d");
  const [kind, setKind] = useState<(typeof KINDS)[number]["v"]>("all");
  const [capability, setCapability] = useState<string>("");
  const [deployment, setDeployment] = useState<string>("");
  const [direction, setDirection] = useState<(typeof DIRECTIONS)[number]["v"]>("up");

  const isDefaultView =
    window === "1d" && kind === "all" && !capability && !deployment;
  const { data: rows, isLoading, isError, isFetching, isPlaceholderData, refetch } = useQuery({
    queryKey: ["movers", window, kind, capability, deployment],
    queryFn: () =>
      api.movers(window, 100, {
        capability: capability || undefined,
        deployment: deployment || undefined,
        entity_kind:
          kind === "application"
            ? "application"
            : kind === "foundation_model"
              ? "foundation_model"
              : undefined,
      }),
    initialData: isDefaultView ? (initial ?? undefined) : undefined,
    // Keep the current rows on screen while a new filter loads.
    placeholderData: keepPreviousData,
  });

  // Apply direction filter + sort client-side. The /movers API
  // returns rows ordered by absolute delta, but the user-visible
  // expectation is "biggest rises" first (or biggest falls when
  // filtered to falling). We re-sort here rather than push the
  // direction param to the API so the cached query stays a single
  // payload regardless of which direction the user is currently
  // viewing.
  const raw = rows ?? [];
  const list = (() => {
    let filtered = raw;
    if (direction === "up") filtered = raw.filter((m) => m.delta > 0);
    else if (direction === "down") filtered = raw.filter((m) => m.delta < 0);
    return [...filtered].sort((a, b) => {
      if (direction === "down") return a.delta - b.delta; // most-negative first
      return b.delta - a.delta; // largest positive first; for "all", positive ranks above negative
    });
  })();

  return (
    <div className="container py-8 md:py-12">
      <div className="mb-6">
        <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
          Trending
        </div>
        <h1 className="editorial mt-2 text-3xl font-semibold leading-tight md:text-4xl">
          What's moving.
        </h1>
        <p className="mt-2 max-w-prose text-sm text-muted-foreground">
          The agents and models whose AgentScore changed most. New
          projects move fastest, because their first readings are still
          arriving.
        </p>
        <ScoringChangeNote window={window} className="mt-2 max-w-prose" />
      </div>

      <div className="mb-4 flex flex-wrap items-center gap-3">
        <ToggleGroup
          label="Direction"
          value={direction}
          onChange={(v) => setDirection(v as (typeof DIRECTIONS)[number]["v"])}
          options={DIRECTIONS.map((d) => ({ v: d.v, label: d.label }))}
        />
        <ToggleGroup
          label="Window"
          value={window}
          onChange={(v) => setWindow(v as (typeof WINDOWS)[number])}
          options={WINDOWS.map((w) => ({ v: w, label: w }))}
        />
        <ToggleGroup
          label="Kind"
          value={kind}
          onChange={(v) => setKind(v as (typeof KINDS)[number]["v"])}
          options={KINDS.map((k) => ({ v: k.v, label: k.label }))}
        />
        <Dropdown
          label="Capability"
          value={capability}
          onChange={setCapability}
          options={CAPABILITIES.map((c) => ({ value: c.v, label: c.label }))}
        />
        <Dropdown
          label="Deployment"
          value={deployment}
          onChange={setDeployment}
          options={DEPLOYMENTS.map((d) => ({ value: d.v, label: d.label }))}
        />
        {(capability || deployment || kind !== "all") && (
          <button
            type="button"
            onClick={() => {
              setCapability("");
              setDeployment("");
              setKind("all");
            }}
            className="text-xs font-mono uppercase tracking-wider text-muted-foreground hover:text-foreground"
          >
            Clear
          </button>
        )}
      </div>

      {isLoading && (
        <p className="rounded-md border border-border bg-card px-4 py-6 text-center text-sm text-muted-foreground md:hidden">
          Loading…
        </p>
      )}
      {!isLoading && list.length === 0 && (
        <div className="rounded-md border border-border bg-card md:hidden">
          {isError ? (
            <LoadError onRetry={() => void refetch()} retrying={isFetching} />
          ) : (
            <p className="px-4 py-6 text-center text-sm text-muted-foreground">
              Nothing moved for these filters in this window.
            </p>
          )}
        </div>
      )}
      {list.length > 0 && (
        <MobileRankList
          className={isPlaceholderData ? "opacity-50" : undefined}
          items={list.map<MobileRankItem>((m) => ({
            slug: m.agent.slug,
            name: m.agent.name,
            label: `${m.agent.entity_kind === "foundation_model" ? "model" : "agent"} · ${m.agent.discovered_via.replace(/_/g, " ")}`,
            rank: m.agent.score?.rank_now ?? null,
            score: m.score_now,
            delta24h: m.delta,
            rankDelta24h: m.agent.score?.rank_delta_24h ?? null,
          }))}
        />
      )}
      <div className="hidden overflow-x-auto rounded-md border border-border bg-card md:block">
        <table className="num w-full min-w-[640px] text-sm">
          <thead className="text-xs uppercase tracking-wider text-muted-foreground">
            <tr className="border-b border-border">
              <th className="px-3 py-2 text-right">Rank</th>
              <th className="px-3 py-2 text-left">Agent</th>
              <th className="px-3 py-2 text-right">24h</th>
              <th className="px-3 py-2 text-right">Score</th>
              <th className="px-3 py-2 text-right">Δ {window}</th>
              <th className="px-3 py-2 text-right hidden md:table-cell">Window start</th>
              <th className="px-3 py-2 text-center w-12">Cmp</th>
              <th className="px-3 py-2 text-center w-12">Watch</th>
            </tr>
          </thead>
          <tbody className={isPlaceholderData ? "opacity-50" : undefined}>
            {isLoading && <TableSkeleton rows={6} cols={8} />}
            {!isLoading && list.length === 0 && (
              <tr>
                <td colSpan={8} className="px-4 py-6 text-center text-muted-foreground">
                  {isError ? (
                    <LoadError onRetry={() => void refetch()} retrying={isFetching} />
                  ) : (
                    "Nothing moved for these filters in this window."
                  )}
                </td>
              </tr>
            )}
            {list.map((m) => (
              <tr
                key={`${m.agent.slug}-${m.agent.id}`}
                className="border-b border-border last:border-b-0"
              >
                <td className="px-3 py-2 text-right font-mono text-muted-foreground">
                  {m.agent.score?.rank_now != null
                    ? `#${m.agent.score.rank_now}`
                    : "—"}
                </td>
                <td className="px-3 py-2">
                  <Link
                    href={`/agents/${m.agent.slug}`}
                    className="font-sans font-medium hover:text-primary"
                  >
                    {m.agent.name}
                  </Link>
                  <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
                    {m.agent.entity_kind === "foundation_model" ? "model" : "agent"}
                    {" · "}
                    {m.agent.discovered_via.replace(/_/g, " ")}
                  </div>
                </td>
                <td className="px-3 py-2 text-right">
                  <RankArrow
                    delta={m.agent.score?.rank_delta_24h ?? null}
                    rankNow={m.agent.score?.rank_now ?? null}
                  />
                </td>
                <td className="px-3 py-2 text-right font-semibold">
                  {formatScore(m.score_now)}
                </td>
                <td className="px-3 py-2 text-right">
                  <MoverChip delta={m.delta} unit="score" />
                </td>
                <td className="px-3 py-2 text-right text-muted-foreground hidden md:table-cell">
                  {m.score_at_window_start === null
                    ? "—"
                    : formatScore(m.score_at_window_start)}
                </td>
                <td className="px-3 py-2 text-center">
                  <CompareTrayToggle slug={m.agent.slug} />
                </td>
                <td className="px-3 py-2 text-center">
                  <WatchToggle slug={m.agent.slug} size="sm" />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

