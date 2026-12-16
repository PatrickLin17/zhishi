# Renderer style ownership

`renderer/styles.css` is the stable entrypoint. Its imports preserve the former global stylesheet's exact cascade order; do not reorder them to group selectors after the fact.

- `00-foundations.css`: Tailwind directives, design tokens, document defaults, focus, scrollbar, and responsive token overrides.
- `10-shell-and-navigation.css`: application shell, navigation, page lifecycle motion, and page headers.
- `20-shared-controls.css`: buttons, selects, shared panels, metrics, and common controls.
- `30-overview-and-people-pages.css`: overview, employee, personal CPD, and position workbenches.
- `40-cycle-demand-and-staffing.css`: cycle demand, requests, staffing comparison, and related responsive rules.
- `50-schedule-workflows.css`: schedule preparation, diagnostics, candidates, publication, and schedule overlays.
- `51-schedule-candidates-and-publication.css`: candidate batches, comparisons, publication and its overlays, split out of `50-` so neither file approaches the line budget.
- `60-attendance-and-data-workflows.css`: attendance, adjustment, table editing, imports, exports, and shared data-entry states.
- `61-import-export-and-table-entry.css`: import preflight, export flow and dense data-entry tables, split out of `60-` for the same reason.
- `70-feedback-and-tables.css`: busy and toast feedback, matrices, dense tables, and adjustment-request surfaces.
- `80-review-settings-and-fairness.css`: conflict review, fairness, scorecards, settings, rules, and their responsive layouts.
- `90-duty-roster-and-final-overrides.css`: duty roster plus the intentionally last cross-page surface overrides.
- `95-theme.css`: light/dark transition behavior and the final dark-theme mappings for shared, page, table, and temporary-layer surfaces.

Shared actions use `.button` plus one semantic variant: `.primary`, `.secondary`, `.quiet`/`.ghost`, `.danger`, or `.danger-button` for the confirmed destructive command. Icon-only controls keep an accessible name and native tooltip, while asynchronous shared buttons expose `aria-busy`; every variant must retain focus, pressed, disabled, and light/dark states. Cross-page action normalization and the flat workbench-surface rule live at the end of `90-duty-roster-and-final-overrides.css` so page-local layout rules cannot silently rebuild a parallel button system.

Run `npm.cmd run check:renderer-styles` after any style change. It compares selector order, custom properties, keyframes, motion declarations, and normalized source content with the baseline anchored to commit `997c00a64adefa551fa0ddd4ac14617c7348c4e9`. It also rejects action gradients, missing semantic variants/disabled combinations, and removal of the flat-surface/conflict de-emphasis contract. An intentional visual change must update the baseline in the same reviewed change; a file move must also preserve import order unless computed-style and native evidence explicitly approves a cascade change.

For an intentional uncommitted visual iteration, `node scripts/renderer-style-contract-check.mjs --write-current-baseline` records the reviewed worktree after contract checks pass. It refuses increases in non-token hardcoded color declarations; after the visual commit exists, re-anchor with `--write-baseline --baseline-commit <commit>` during closeout.

The 3,600-line upper budget prevents another global hotspot. Foundations and the final theme mapping remain explicit ownership exceptions even if either falls below 500 lines, because each is one complete, stable boundary.
