import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, relative, resolve } from "node:path";
import postcss from "postcss";
import { readExpandedRendererStyles, rendererStyleSources } from "./renderer-style-source.mjs";

const repoRoot = resolve(import.meta.dirname, "..");
const baselinePath = resolve(repoRoot, "renderer/styles/style-contract-baseline.json");
const writeBaseline = process.argv.includes("--write-baseline");
const writeCurrentBaseline = process.argv.includes("--write-current-baseline");
const allowHardcodedColorIncrease = process.argv.includes("--allow-hardcoded-color-increase");
const baselineCommitIndex = process.argv.indexOf("--baseline-commit");
const baselineCommit = baselineCommitIndex >= 0 ? process.argv[baselineCommitIndex + 1] : null;
const failures = [];
const sha256 = (value) => createHash("sha256").update(value).digest("hex");
const ownershipExceptions = new Map([
  ["renderer/styles/00-foundations.css", "Tokens and document foundations form one stable boundary even below 500 lines."],
  ["renderer/styles/95-theme.css", "Final light/dark mappings form one stable cross-page boundary even below 500 lines."],
]);
const rawColorPattern = /#[\da-f]{3,8}\b|\brgba?\([^)]*\)/gi;
const canonicalFontStack = [
  "Microsoft YaHei UI",
  "Microsoft YaHei",
  "Segoe UI Variable Text",
  "Segoe UI",
  "sans-serif",
];
const allowedFontFamilyValues = new Set([
  "var(--font-family-sans)",
  "var(--font-family-mono)",
  "inherit",
]);
const allowedFontWeightValues = new Set([
  "400",
  "700",
  "inherit",
  "var(--font-weight-regular)",
  "var(--font-weight-bold)",
]);

function fontStackParts(value) {
  return value
    .split(",")
    .map((part) => part.trim().replace(/^["']|["']$/g, ""))
    .filter(Boolean);
}

function isCanonicalFontStack(value) {
  const parts = fontStackParts(value);
  return parts.length === canonicalFontStack.length
    && parts.every((part, index) => part === canonicalFontStack[index]);
}

function rendererScriptFiles(directory, result = []) {
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const fullPath = resolve(directory, entry.name);
    if (entry.isDirectory()) rendererScriptFiles(fullPath, result);
    else if (/\.(?:ts|tsx)$/.test(entry.name)) result.push(fullPath);
  }
  return result;
}

function atContext(node) {
  const parts = [];
  for (let parent = node.parent; parent; parent = parent.parent) {
    if (parent.type === "atrule") parts.unshift(`@${parent.name} ${parent.params}`.trim());
  }
  return parts.join(" > ");
}

function ruleContext(node) {
  if (node.parent?.type === "rule") return node.parent.selector;
  return atContext(node) || ":root";
}

function insideKeyframes(node) {
  for (let parent = node.parent; parent; parent = parent.parent) {
    if (parent.type === "atrule" && /keyframes$/i.test(parent.name)) return true;
  }
  return false;
}

function buildInventory(css) {
  const normalizedCss = css.replaceAll("\r\n", "\n");
  const root = postcss.parse(normalizedCss, { from: "renderer/styles.css" });
  const selectorOrder = [];
  const customProperties = [];
  const keyframes = [];
  const motionDeclarations = [];
  let declarationCount = 0;
  let hardcodedColorDeclarationCount = 0;

  root.walkRules((rule) => {
    if (!insideKeyframes(rule)) selectorOrder.push({ at: atContext(rule), selector: rule.selector });
  });
  root.walkAtRules((rule) => {
    if (/keyframes$/i.test(rule.name)) {
      keyframes.push({ at: atContext(rule), name: rule.params, sha256: sha256(rule.toString()) });
    }
  });
  root.walkDecls((declaration) => {
    declarationCount += 1;
    const item = {
      at: atContext(declaration),
      context: ruleContext(declaration),
      property: declaration.prop,
      value: declaration.value,
      important: declaration.important,
    };
    if (declaration.prop.startsWith("--")) customProperties.push(item);
    if (!declaration.prop.startsWith("--") && rawColorPattern.test(declaration.value)) {
      hardcodedColorDeclarationCount += 1;
    }
    rawColorPattern.lastIndex = 0;
    if (/^(animation|transition|transform|opacity|will-change|transition-behavior)/.test(declaration.prop)) {
      motionDeclarations.push(item);
    }
  });

  const motionTokens = customProperties.filter(({ property }) =>
    property.startsWith("--motion-") || /^--scrollbar-overlay-fade-(?:in|out)-(?:duration|ease)$/.test(property),
  );
  return {
    source: {
      bytes: Buffer.byteLength(normalizedCss),
      lines: normalizedCss.split("\n").length,
      sha256: sha256(normalizedCss),
      declarationCount,
    },
    selectorOrder,
    selectorOrderSha256: sha256(JSON.stringify(selectorOrder)),
    customProperties,
    customPropertiesSha256: sha256(JSON.stringify(customProperties)),
    keyframes,
    keyframesSha256: sha256(JSON.stringify(keyframes)),
    motionTokens,
    motionTokensSha256: sha256(JSON.stringify(motionTokens)),
    motionDeclarationCount: motionDeclarations.length,
    motionDeclarationsSha256: sha256(JSON.stringify(motionDeclarations)),
    hardcodedColorDeclarationCount,
  };
}

function checkThemeContract() {
  const entry = readFileSync(resolve(repoRoot, "renderer/styles.css"), "utf8");
  const foundations = readFileSync(resolve(repoRoot, "renderer/styles/00-foundations.css"), "utf8");
  const themeCss = readFileSync(resolve(repoRoot, "renderer/styles/95-theme.css"), "utf8");
  const themeModule = readFileSync(resolve(repoRoot, "renderer/theme.ts"), "utf8");
  const settingsPage = readFileSync(resolve(repoRoot, "renderer/pages/SettingsPage.tsx"), "utf8");
  const indexHtml = readFileSync(resolve(repoRoot, "index.html"), "utf8");
  const imports = [...entry.matchAll(/^@import\s+["']\.\/(styles\/[^"']+)["'];\s*$/gm)].map((match) => match[1]);
  if (imports.at(-1) !== "styles/95-theme.css") failures.push("renderer/styles/95-theme.css must remain the final style import");
  for (const required of [
    "--color-bg",
    "--color-surface-raised",
    "--color-control-bg",
    "--color-table-header",
    "--color-backdrop",
    "--color-action-secondary-bg",
    "--color-action-primary-hover",
    "--color-action-danger-solid",
  ]) {
    if (!foundations.includes(required)) failures.push(`missing semantic theme token: ${required}`);
  }
  if (!foundations.includes(':root[data-theme="dark"]')) failures.push("dark semantic token mapping is missing");
  if (!themeModule.includes('THEME_STORAGE_KEY = "scheduler:theme"') || !indexHtml.includes('const key = "scheduler:theme"')) {
    failures.push("pre-paint and renderer theme storage keys differ");
  }
  if (/prefers-color-scheme|prefers-reduced-motion/.test(themeCss)) {
    failures.push("theme CSS must preserve the explicit local choice and the project motion contract");
  }
  for (const required of [
    "--motion-theme: 520ms",
    "--motion-theme-ease: cubic-bezier(0.65, 0, 0.35, 1)",
  ]) {
    if (!foundations.includes(required)) failures.push(`missing shared theme motion token: ${required}`);
  }
  if (!themeCss.includes("transition-timing-function: var(--motion-theme-ease)")) {
    failures.push("theme fallback must use the shared nonlinear theme easing");
  }
  for (const required of [
    "THEME_TRANSITION_SECONDS = 0.52",
    "animation.reverse()",
    "bridgeThemeControlPointer",
    'document.addEventListener("pointerdown", bridgeThemeControlPointer, true)',
    'pseudoElement: "::view-transition-new(root)"',
    "startThemeTransition(root, theme)",
    'root.dataset.themeTransitioning = "true"',
    "const alreadyTransitioning",
  ]) {
    if (!themeModule.includes(required)) failures.push(`missing interruptible theme transition contract: ${required}`);
  }
  if (!settingsPage.includes("duration: THEME_TRANSITION_SECONDS")) {
    failures.push("theme segmented indicator must share the theme transition duration");
  }
  if (!settingsPage.includes('data-theme-value="light"') || !settingsPage.includes('data-theme-value="dark"')) {
    failures.push("theme controls must expose stable values to the rapid reverse pointer bridge");
  }
  if (/clipPath|themeMotion|--theme-transition-[xy]/.test(themeModule)) {
    failures.push("theme transition must not restore the non-interruptible radial reveal state");
  }
  const parsedTheme = postcss.parse(themeCss, { from: "renderer/styles/95-theme.css" });
  parsedTheme.walkDecls((declaration) => {
    if (declaration.prop.startsWith("--")) return;
    if (rawColorPattern.test(declaration.value)) {
      failures.push(`renderer/styles/95-theme.css uses a raw color in ${ruleContext(declaration)}; use a semantic token`);
    }
    rawColorPattern.lastIndex = 0;
  });
}

function checkActionHierarchyContract(css) {
  const requiredFragments = [
    ".button.primary",
    ".button.quiet",
    ".button.danger",
    ".button.danger-button",
    ".button.primary:disabled",
    ".button.danger-button:disabled",
    ".button.quiet:disabled",
    ".icon-only-button:disabled",
    ".button[aria-busy=\"true\"]",
    ".button:focus-visible",
  ];
  for (const fragment of requiredFragments) {
    if (!css.includes(fragment)) failures.push(`missing shared action hierarchy contract: ${fragment}`);
  }

  const actionSelectorPattern = /(?:^|[\s,.>])(?:\.button|\.mini-button|\.mini-link-button|\.icon-only-button|\.panel-action-button|\.request-decision-action)(?=$|[\s,:.[>+~])/;
  const root = postcss.parse(css, { from: "renderer/styles.css" });
  root.walkRules((rule) => {
    if (!actionSelectorPattern.test(rule.selector)) return;
    rule.walkDecls((declaration) => {
      if (/gradient\(/i.test(declaration.value)) {
        failures.push(`action variant uses a gradient in ${rule.selector}; use semantic action tokens`);
      }
    });
  });

  for (const fragment of [
    "--surface-wash: var(--color-surface-raised)",
    ".conflict-focus-fact",
    ".conflict-context-empty",
    "border-left-width: 1px",
  ]) {
    if (!css.includes(fragment)) failures.push(`missing anti-template surface contract: ${fragment}`);
  }
}

function checkStickyHeaderContract(css) {
  for (const fragment of [
    ".table-shell.table-shell-flat:not(.matrix)",
    "overflow-y: visible",
    ".table-shell.header-stuck th",
    "var(--shadow-sticky-header)",
  ]) {
    if (!css.includes(fragment)) failures.push(`missing sticky table header contract: ${fragment}`);
  }
}

function checkThemeSensitiveSurfaceContract(css) {
  const themeSensitiveSelectorPattern = /(?:page-header|details|summary|disclosure|accordion|collapse|expand|toggle|popover|option|select-search|stepper|snapshot|staffing-cell|inspector-reasons|export-flow-step|slider)/i;
  const root = postcss.parse(css, { from: "renderer/styles.css" });
  root.walkRules((rule) => {
    if (!themeSensitiveSelectorPattern.test(rule.selector)) return;
    rule.walkDecls((declaration) => {
      if (!/^(?:background|background-color)$/.test(declaration.prop) || declaration.prop.startsWith("--")) return;
      if (rawColorPattern.test(declaration.value)) {
        failures.push(`theme-sensitive surface uses a raw background in ${rule.selector}; use a semantic theme token`);
      }
      rawColorPattern.lastIndex = 0;
    });
  });
}

function checkFontSystemContract(css) {
  const root = postcss.parse(css.replaceAll("\r\n", "\n"), { from: "renderer/styles.css" });
  const fontTokenDeclarations = {
    "--font-family-sans": [],
    "--font-family-mono": [],
    "--font-weight-regular": [],
    "--font-weight-bold": [],
  };
  root.walkAtRules((rule) => {
    if (/^font-face$/i.test(rule.name)) {
      failures.push(`@font-face is not allowed; the interface uses Windows-installed fonts through --font-family-sans (${atContext(rule) || "@font-face"})`);
    }
  });
  root.walkDecls((declaration) => {
    const value = declaration.value.trim();
    const compactValue = value.replace(/\s+/g, " ");
    if (declaration.prop === "font-family" && !allowedFontFamilyValues.has(compactValue)) {
      failures.push(`font-family in ${ruleContext(declaration)} must use the shared font token; found: ${value}`);
    }
    if (declaration.prop === "font" && value !== "inherit") {
      failures.push(`font shorthand in ${ruleContext(declaration)} must be inherit; set family and weight through tokens`);
    }
    if (declaration.prop === "font-weight" && !allowedFontWeightValues.has(compactValue)) {
      failures.push(`font-weight in ${ruleContext(declaration)} must be 400 or 700 through the shared tokens; found: ${value}`);
    }
    if (declaration.prop === "font-size") {
      const pixelSize = /^(\d+(?:\.\d+)?)px$/.exec(compactValue);
      if (pixelSize && Number(pixelSize[1]) > 0 && Number(pixelSize[1]) < 12) {
        failures.push(`font-size in ${ruleContext(declaration)} must be at least 12px; found: ${value}`);
      }
    }
    if (declaration.prop === "--font-family-sans") {
      fontTokenDeclarations[declaration.prop].push(declaration);
      if (!isCanonicalFontStack(value)) {
        failures.push(`--font-family-sans must stay on the Windows stack: ${canonicalFontStack.join(" → ")}`);
      }
    }
    if (declaration.prop === "--font-family-mono") {
      fontTokenDeclarations[declaration.prop].push(declaration);
      if (value.replace(/\s+/g, "") !== "var(--font-family-sans)") {
        failures.push("--font-family-mono must alias --font-family-sans so technical text keeps the same typeface");
      }
    }
    if (declaration.prop === "--font-weight-regular" || declaration.prop === "--font-weight-bold") {
      fontTokenDeclarations[declaration.prop].push(declaration);
      const expected = declaration.prop === "--font-weight-regular" ? "400" : "700";
      if (value !== expected) failures.push(`${declaration.prop} must remain ${expected}`);
    }
    if (["--font-weight-medium", "--font-weight-semibold", "--font-mono"].includes(declaration.prop)) {
      failures.push(`obsolete font token ${declaration.prop} must not be declared`);
    }
  });
  for (const [token, declarations] of Object.entries(fontTokenDeclarations)) {
    if (declarations.length !== 1) failures.push(`${token} must be declared exactly once (found ${declarations.length})`);
  }

  const indexHtml = readFileSync(resolve(repoRoot, "index.html"), "utf8");
  const splashFamilies = [...indexHtml.matchAll(/font-family:\s*([^;]+);/g)].map((match) => match[1].trim());
  if (!splashFamilies.length) failures.push("index.html must declare the shared font stack for the startup splash");
  for (const family of splashFamilies) {
    if (!isCanonicalFontStack(family)) failures.push(`index.html font-family must match --font-family-sans; found: ${family}`);
  }
  for (const weight of [...indexHtml.matchAll(/font-weight:\s*([^;}]+)/g)].map((match) => match[1].trim())) {
    if (!allowedFontWeightValues.has(weight)) failures.push(`index.html font-weight must be 400 or 700; found: ${weight}`);
  }

  const tailwindConfig = readFileSync(resolve(repoRoot, "tailwind.config.cjs"), "utf8");
  if (/Segoe|YaHei|PingFang|Noto Sans/i.test(tailwindConfig)) {
    failures.push("tailwind.config.cjs must not duplicate raw font families; use the root CSS tokens");
  }
  for (const [label, pattern] of [
    ["fontFamily.sans", /sans:\s*\[\s*["']var\(--font-family-sans\)["']\s*\]/],
    ["fontFamily.mono", /mono:\s*\[\s*["']var\(--font-family-mono\)["']\s*\]/],
    ["fontWeight.normal", /normal:\s*["']var\(--font-weight-regular\)["']/],
    ["fontWeight.medium", /medium:\s*["']var\(--font-weight-regular\)["']/],
    ["fontWeight.semibold", /semibold:\s*["']var\(--font-weight-bold\)["']/],
    ["fontWeight.bold", /bold:\s*["']var\(--font-weight-bold\)["']/],
  ]) {
    if (!pattern.test(tailwindConfig)) failures.push(`tailwind.config.cjs ${label} must use the shared CSS token`);
  }

  for (const source of rendererScriptFiles(resolve(repoRoot, "renderer"))) {
    const sourcePath = relative(repoRoot, source).replaceAll("\\", "/");
    readFileSync(source, "utf8").split(/\r?\n/).forEach((line, index) => {
      if (/font-family\s*:/i.test(line)) {
        failures.push(`${sourcePath}:${index + 1} declares font-family outside the shared CSS tokens`);
      }
      if (
        /fontFamily\s*:/.test(line)
        && !/fontFamily\s*:\s*(?:styles\.fontFamily|["']var\(--font-family-sans\)["'])/.test(line)
      ) {
        failures.push(`${sourcePath}:${index + 1} declares fontFamily outside the shared root token`);
      }
      if (
        /fontWeight\s*:/.test(line)
        && !/fontWeight\s*:\s*(?:400|700|["']var\(--font-weight-(?:regular|bold)\)["'])/.test(line)
      ) {
        failures.push(`${sourcePath}:${index + 1} declares fontWeight outside the 400/700 scale`);
      }
    });
  }
}

function checkOwnership(sources) {
  if (JSON.stringify(sources) !== JSON.stringify(rendererStyleSources)) {
    failures.push(`style import order changed: ${JSON.stringify(sources)}`);
    return;
  }
  for (const source of sources) {
    const css = readFileSync(resolve(repoRoot, source), "utf8");
    const lines = css.split(/\r?\n/).length;
    if (lines > 3600) failures.push(`${source}: ${lines} lines exceeds the 3600-line ownership budget`);
    if (lines < 500 && !ownershipExceptions.has(source)) {
      failures.push(`${source}: ${lines} lines is too small to be a meaningful ownership boundary`);
    }
    if (/^@import\b/m.test(css)) failures.push(`${source}: nested imports are not allowed`);
  }
}

const { css, sources } = readExpandedRendererStyles(repoRoot);
const inventory = buildInventory(css);
checkThemeContract();
checkActionHierarchyContract(css);
checkThemeSensitiveSurfaceContract(css);
checkStickyHeaderContract(css);
checkFontSystemContract(css);

if (writeCurrentBaseline) {
  checkOwnership(sources);
  const previous = JSON.parse(readFileSync(baselinePath, "utf8"));
  if (!allowHardcodedColorIncrease && inventory.hardcodedColorDeclarationCount > (previous.hardcodedColorDeclarationCount ?? Number.POSITIVE_INFINITY)) {
    failures.push(`hardcoded color declarations increased from ${previous.hardcodedColorDeclarationCount} to ${inventory.hardcodedColorDeclarationCount}`);
  }
  if (failures.length) throw new Error(failures.join("\n"));
  const baselineInventory = { baselineCommit: null, baselineSource: "reviewed-worktree", ...inventory };
  writeFileSync(baselinePath, `${JSON.stringify(baselineInventory, null, 2)}\n`, "utf8");
  console.log(JSON.stringify({ check: "renderer-style-contract-baseline", status: "written", baselineSource: baselineInventory.baselineSource, ...baselineInventory.source }, null, 2));
  process.exit(0);
}

if (writeBaseline) {
  if (!baselineCommit) throw new Error("--write-baseline requires --baseline-commit <commit>");
  const baselineCss = execFileSync("git", ["show", `${baselineCommit}:renderer/styles.css`], { cwd: repoRoot, encoding: "utf8" });
  const baselineInventory = { baselineCommit, ...buildInventory(baselineCss) };
  mkdirSync(dirname(baselinePath), { recursive: true });
  writeFileSync(baselinePath, `${JSON.stringify(baselineInventory, null, 2)}\n`, "utf8");
  console.log(JSON.stringify({ check: "renderer-style-contract-baseline", status: "written", baselineCommit, ...baselineInventory.source }, null, 2));
  process.exit(0);
}

checkOwnership(sources);
const baseline = JSON.parse(readFileSync(baselinePath, "utf8"));
for (const key of [
  "source",
  "selectorOrder",
  "selectorOrderSha256",
  "customProperties",
  "customPropertiesSha256",
  "keyframes",
  "keyframesSha256",
  "motionTokens",
  "motionTokensSha256",
  "motionDeclarationCount",
  "motionDeclarationsSha256",
  "hardcodedColorDeclarationCount",
]) {
  if (JSON.stringify(inventory[key]) !== JSON.stringify(baseline[key])) failures.push(`${key} differs from the visual baseline`);
}

if (failures.length) {
  console.error(JSON.stringify({ check: "renderer-style-contract", status: "failed", failures }, null, 2));
  process.exit(1);
}
console.log(JSON.stringify({
  check: "renderer-style-contract",
  status: "passed",
  sources,
  selectors: inventory.selectorOrder.length,
  customProperties: inventory.customProperties.length,
  keyframes: inventory.keyframes.length,
  motionTokens: inventory.motionTokens.length,
  motionDeclarations: inventory.motionDeclarationCount,
  hardcodedColorDeclarations: inventory.hardcodedColorDeclarationCount,
  ownershipExceptions: Object.fromEntries(ownershipExceptions),
}, null, 2));
