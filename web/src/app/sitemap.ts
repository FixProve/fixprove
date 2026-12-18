// Sitemap for search engines (Google Search Console, Bing Webmaster Tools).
// Lists the public pages only. Added 2026-12-18 at Yehor's request.
import type { MetadataRoute } from "next";

export const dynamic = "force-static";

const BASE = "https://fixprove.dev";

export default function sitemap(): MetadataRoute.Sitemap {
  return ["/", "/app", "/demo", "/privacy", "/terms"].map((path) => ({
    url: `${BASE}${path}`,
  }));
}
