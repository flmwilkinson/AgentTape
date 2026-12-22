import Link from "next/link";

// The one finding from the data worth telling someone about, on the home
// page between the rankings and the browse sections. Figures are fixed:
// they come from the article's sample (public/data/*.csv), so change
// them only when the article is redone.
const STORY = {
  href: "/articles/half-of-new-ai-agents-stop",
  stat: "54%",
  title: "Half the AI agents we found in October have already stopped",
  body: "We followed 263 of them from the day they were found. By 21 December, 142 had gone at least a month without a commit, and a third never got past their first week.",
};

export function DataStory() {
  return (
    <section>
      <Link
        href={STORY.href}
        className="group grid gap-4 rounded-md border border-border bg-editorial p-6 transition-colors hover:border-foreground/30 md:grid-cols-[auto_1fr] md:items-center md:gap-8 md:p-8"
      >
        <div className="num text-5xl font-semibold md:text-6xl">{STORY.stat}</div>
        <div>
          <h2 className="editorial text-2xl font-semibold leading-tight group-hover:text-primary md:text-3xl">
            {STORY.title}
          </h2>
          <p className="mt-2 max-w-2xl text-sm leading-relaxed text-muted-foreground md:text-base">
            {STORY.body}
          </p>
          <p className="mt-3 text-sm font-medium text-primary">Read the finding →</p>
        </div>
      </Link>
    </section>
  );
}
