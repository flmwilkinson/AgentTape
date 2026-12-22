"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Star } from "lucide-react";
import { cn } from "@/lib/utils";
import { SearchCombobox } from "@/components/search-combobox";
import { CompareNavLink } from "@/components/compare-tray";
import { ThemeToggle } from "@/components/theme-toggle";

// Top nav, most-wanted first: the two rankings (Models, then agents by
// Sector), then what changed, then the baskets. Keep the order the same
// in nav-mobile.tsx and site-footer.tsx. The search box autocompletes via /search/suggest
// so a user typing "gemini" gets Gemini matches first, not unrelated
// description hits.
const NAV: { href: string; label: string }[] = [
  { href: "/", label: "Home" },
  { href: "/models", label: "Models" },
  { href: "/sectors", label: "Sectors" },
  { href: "/trending", label: "Trending" },
  { href: "/new", label: "New" },
  { href: "/indexes", label: "Indexes" },
  { href: "/search", label: "Search" },
  { href: "/articles", label: "Articles" },
];

export function NavDesktop() {
  const pathname = usePathname();
  // The /search page has its own bigger search input. Showing the
  // nav-bar combobox there as well gives users two inputs that behave
  // differently — confusing. Hide the small one when we're already on
  // /search.
  const onSearchPage = pathname.startsWith("/search");
  return (
    <header className="hidden md:block sticky top-0 z-40 w-full border-b border-border bg-background/80 backdrop-blur">
      <div className="container flex h-14 items-center gap-6">
        <Link
          href="/"
          className="font-mono text-sm font-semibold tracking-[0.18em] uppercase"
        >
          AgentTape
        </Link>
        <nav className="flex items-center gap-1 text-sm">
          {NAV.map((n) => {
            const active =
              n.href === "/"
                ? pathname === "/"
                : pathname.startsWith(n.href);
            return (
              <Link
                key={n.href}
                href={n.href}
                className={cn(
                  "rounded-md px-3 py-1.5 text-muted-foreground transition-colors hover:text-foreground",
                  active && "text-foreground",
                )}
              >
                {n.label}
              </Link>
            );
          })}
        </nav>
        {!onSearchPage && <SearchCombobox className="ml-auto w-64" />}
        {onSearchPage && <div className="ml-auto" />}
        <div className="flex items-center gap-3 text-xs text-muted-foreground">
          <CompareNavLink />
          <Link
            href="/watchlist"
            className={cn(
              "inline-flex items-center gap-1 hover:text-foreground",
              pathname.startsWith("/watchlist") && "text-foreground",
            )}
            aria-label="Watchlist"
          >
            <Star className="h-3.5 w-3.5" />
            <span>Watchlist</span>
          </Link>
          <Link href="/methodology" className="hover:text-foreground">
            Methodology
          </Link>
          <ThemeToggle />
        </div>
      </div>
    </header>
  );
}
