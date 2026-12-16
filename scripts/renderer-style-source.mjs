import { readFileSync } from "node:fs";
import { resolve } from "node:path";

export const rendererStyleSources = [
  "renderer/styles/00-foundations.css",
  "renderer/styles/10-shell-and-navigation.css",
  "renderer/styles/20-shared-controls.css",
  "renderer/styles/30-overview-and-people-pages.css",
  "renderer/styles/40-cycle-demand-and-staffing.css",
  "renderer/styles/50-schedule-workflows.css",
  "renderer/styles/51-schedule-candidates-and-publication.css",
  "renderer/styles/60-attendance-and-data-workflows.css",
  "renderer/styles/61-import-export-and-table-entry.css",
  "renderer/styles/70-feedback-and-tables.css",
  "renderer/styles/80-review-settings-and-fairness.css",
  "renderer/styles/90-duty-roster-and-final-overrides.css",
  "renderer/styles/95-theme.css",
];

export function readExpandedRendererStyles(repoRoot) {
  const entryPath = resolve(repoRoot, "renderer/styles.css");
  const entry = readFileSync(entryPath, "utf8");
  const imports = [...entry.matchAll(/^@import\s+["']\.\/(styles\/[^"']+)["'];\s*$/gm)]
    .map((match) => `renderer/${match[1].replaceAll("\\", "/")}`);
  if (!imports.length) return { css: entry, sources: ["renderer/styles.css"] };
  const separators = new Map([
    ["renderer/styles/70-feedback-and-tables.css", "\n\n"],
  ]);
  return {
    css: imports.map((source, index) => {
      const css = readFileSync(resolve(repoRoot, source), "utf8");
      if (index === imports.length - 1) return css;
      return `${css}${separators.get(source) || "\n"}`;
    }).join(""),
    sources: imports,
  };
}
