import type { ReactNode } from "react";

// Shared text styles for the plain-prose pages: /privacy, /terms,
// /contact.

export function PolicyHeader({
  kicker,
  title,
  children,
}: {
  kicker: string;
  title: string;
  children?: ReactNode;
}) {
  return (
    <>
      <div className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
        {kicker}
      </div>
      <h1 className="editorial mt-3 text-3xl font-semibold leading-tight md:text-4xl">
        {title}
      </h1>
      {children && (
        <p className="mt-4 max-w-2xl text-base text-muted-foreground">{children}</p>
      )}
    </>
  );
}

export function H2({ children }: { children: ReactNode }) {
  return (
    <h2 className="editorial mt-10 text-xl font-semibold leading-snug">
      {children}
    </h2>
  );
}

export function P({ children }: { children: ReactNode }) {
  return <p className="mt-3 text-sm leading-relaxed text-foreground/85">{children}</p>;
}

export function Bullets({ children }: { children: ReactNode }) {
  return (
    <ul className="mt-3 list-disc space-y-2 pl-5 text-sm leading-relaxed text-foreground/85">
      {children}
    </ul>
  );
}

export function Ext({ href, children }: { href: string; children: ReactNode }) {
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

export function Code({ children }: { children: ReactNode }) {
  return (
    <code className="font-mono text-xs bg-muted px-1.5 py-0.5 rounded">
      {children}
    </code>
  );
}
