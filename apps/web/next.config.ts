import createMDX from "@next/mdx";
import type { NextConfig } from "next";

const withMDX = createMDX({
  // remark/rehype plugins go here when we want them; for now the
  // article surface is custom-component-heavy and pure markdown
  // syntax is enough for the prose blocks.
});

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // The changelog and about pages became part of the methodology page.
  async redirects() {
    return [
      {
        source: "/methodology/changelog",
        destination: "/methodology#changes",
        permanent: true,
      },
      { source: "/about", destination: "/methodology", permanent: true },
    ];
  },
  transpilePackages: ["@agenttape/shared"],
  // Tell Next that .mdx files are routable / importable as pages and
  // components. We don't actually route any /pages/*.mdx — the only
  // role MDX plays here is "import an .mdx article body as a React
  // component" — but the extension still has to be allowed.
  pageExtensions: ["ts", "tsx", "mdx"],
  // Per-page budget while prerendering at build (default 60s). Build-time
  // API calls get a 30s timeout and retries (lib/api-client.ts), so a
  // slow API mid-deploy needs more headroom than the default.
  staticPageGenerationTimeout: 180,
};

export default withMDX(nextConfig);
