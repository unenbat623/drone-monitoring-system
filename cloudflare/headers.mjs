// Writes dashboard/out/_headers: the same security headers as observation/dashboard/api.py,
// with one hash for each inline script that Next.js put in the page.
import { createHash } from "node:crypto";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";

const out = new URL("../dashboard/out/", import.meta.url);
const pages = ["", ...readdirSync(out, { withFileTypes: true })
  .filter(entry => entry.isDirectory() && !entry.name.startsWith("_") && entry.name !== "404").map(entry => entry.name + "/")];
const rules = ["/*", "  X-Content-Type-Options: nosniff", "  X-Frame-Options: DENY", "  Referrer-Policy: no-referrer",
  "  Permissions-Policy: camera=(), microphone=(), geolocation=()"];
for (const page of pages) {
  const html = readFileSync(new URL(page + "index.html", out), "utf8");
  if (!html.includes("Simulation only")) throw new Error(`/${page} has no simulation notice: build with NEXT_PUBLIC_SIMULATION_SNAPSHOT=1`);
  const hashes = [...html.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/g)].filter(match => match[1])
    .map(match => `'sha256-${createHash("sha256").update(match[1]).digest("base64")}'`);
  const policy = "  Content-Security-Policy: default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    + "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; "
    + `script-src 'self' ${[...new Set(hashes)].join(" ")}`;
  if (policy.length > 2000) throw new Error("Cloudflare ignores header lines above 2,000 characters");
  rules.push("/" + page, policy);
}
writeFileSync(new URL("_headers", out), rules.join("\n") + "\n");
