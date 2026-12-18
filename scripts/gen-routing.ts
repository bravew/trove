#!/usr/bin/env bun
/**
 * Stage 4: Generate `docs/routing.md` — a marketplace-wide routing index.
 *
 * Reads every skill template's frontmatter (`name`, `description`,
 * `triggers`, `paths`) plus its owning plugin (from `plugins/<name>/plugin.yaml`)
 * and emits a concise per-plugin routing table. The output is meant to live
 * alongside the docs and be linked from preamble tier 3+.
 *
 * Rendering lives in scripts/lib/routing.ts so the Google package writer can
 * emit host-filtered fragments during build:plugins without reading a
 * previous run's output.
 *
 * Usage:
 *   bun run build:routing                    # Generate
 *   bun run build:routing -- --dry-run       # Freshness check
 */

import * as fs from "fs";
import * as path from "path";
import { ROOT } from "./lib/skill-parser";
import { collectRouting, renderRouting } from "./lib/routing";

const DRY_RUN = process.argv.includes("--dry-run");

const built = renderRouting(collectRouting(ROOT));
const content = built.aggregate;
const outputPath = path.join(ROOT, "docs", "routing.md");

if (DRY_RUN) {
  const existing = fs.existsSync(outputPath) ? fs.readFileSync(outputPath, "utf-8") : "";
  if (existing !== content) {
    console.log(`STALE: docs/routing.md`);
    console.error("\nGenerated routing index is stale. Run: bun run build:routing");
    process.exit(1);
  }
  console.log(`FRESH: docs/routing.md`);
} else {
  fs.mkdirSync(path.dirname(outputPath), { recursive: true });
  fs.writeFileSync(outputPath, content);
  for (const [pluginName, fragment] of built.fragments) {
    const fragmentPath = path.join(ROOT, "plugins", pluginName, "routing.md");
    fs.writeFileSync(fragmentPath, fragment);
    console.log(`GENERATED: ${path.relative(ROOT, fragmentPath)}`);
  }
  const lines = content.split("\n").length;
  const tokens = Math.round(content.length / 4);
  console.log(`GENERATED: docs/routing.md (${lines} lines, ~${tokens} tokens)`);
}

console.log("\n✓ Routing generation complete.");
