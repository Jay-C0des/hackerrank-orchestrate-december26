# AdWise interactive control audit

Scope: the visible, user-facing controls in the four-destination interface after the UX simplification. The table records the action, the implementation, and the browser smoke result.

| Control | Intended action | Result |
|---|---|---|
| AdWise logo | Return to Overview through `#overview` | Pass: native link destination; navigation uses the existing hash route. |
| Overview, Campaigns, Data & Reports, Settings navigation | Open the named destination; keyboard activation follows native anchor behavior | Pass: all four destinations and active route are exercised in `ui/smoke_test.html`; unique IDs checked on each rendered view. |
| Sidebar menu button | Collapse/expand on desktop, open/close on narrow screens | Pass: desktop toggle and restore checked. Button exposes `aria-controls` and `aria-expanded`. |
| Header theme button | Toggle light/dark and persist preference | Pass: theme change, localStorage persistence after refresh, and both palette checks. |
| Overview “Review recommendations” | Open Campaigns with attention-priority filter applied | Pass: filter appears; “Show all campaigns” resets it. |
| Overview “Review campaign” links | Open the selected campaign recommendation | Pass: campaign detail route checked. Native anchors include destinations. |
| Campaign search | Filter by campaign or client text | Pass: search used to open a campaign; input handler updates rows. |
| Client and objective filters | Limit the visible campaign list | Pass: both controls exercised. |
| Sort dropdown | Sort campaigns by name or budget/spend | Pass: selection changes order mode and remains selected after rerender. |
| Campaign name links | Open that campaign’s recommendation | Pass: link route and decision detail checked. |
| Client name links | Open the associated client detail | Pass: client label route and detail view checked. |
| “View recommendation” / “View details” | Open the campaign detail for the current workspace | Pass: campaign detail route checked; imported workspaces say “View details.” |
| Decision date dropdown | Select a decision cutoff; default to latest `as_of` | Pass: latest date and a manually selected alternate are checked. |
| “Why this recommendation?” and “More details” disclosures | Reveal cited evidence and advanced metrics, experiments, creative notes, and identifiers | Pass: closed-by-default advanced disclosure and its open state checked. Uses native `<details>/<summary>`. |
| Data & Reports: “Use benchmark” / “Use imported data” | Switch between isolated workspaces | Pass: both directions checked; unavailable imported mode is disabled before import. Switching resets filters. |
| CSV file picker | Select a local CSV for preview | Pass: upload input and automatic client/campaign mapping exercised. The visible label has button role, tab stop, and Enter/Space handling. |
| Column mapping dropdowns | Adjust automatic matches when needed | Pass: auto-detected client mapping checked; controls are label-associated and inside a collapsed advanced mapping section. |
| “Confirm import” / “Cancel” | Save validated rows to IndexedDB / discard preview | Pass: both actions checked; imported grouping confirmed. |
| “Clear imported data” | Remove the local CSV workspace after confirmation | Pass: smoke test confirms and verifies return to Benchmark. Canceling the browser confirmation leaves the data in place by implementation. |
| Campaign summary and detailed CSV exports | Download workspace-specific reports | Pass: both exports checked in Benchmark and Imported Data; imported exports contain descriptive rows only. |
| Settings theme switch | Change the same persisted appearance preference as the header button | Pass: switch changes and restores theme; status and header remain synchronized. |
| Settings “Manage data” link | Open Data & Reports | Pass: route exercised. |
| Disabled “Use imported data” before a CSV exists | Prevent switching to a workspace that does not exist | Pass by design; becomes enabled after an import. |
| Benchmark/Imported mode chip | Identify the current workspace; status display, not a control | Pass: mode changes checked and synthetic benchmark label is visible on Overview. |

## Removed or relocated controls

- Replaced eight navigation sections with Overview, Campaigns, Data & Reports, and Settings. Client details open from client names in Campaigns. Performance metrics, experiments, and evidence live in campaign details. Reports and CSV sources share Data & Reports.
- Removed the global search that only worked on selected pages; campaign search now lives beside campaign filters.
- Removed the duplicate profile/settings shortcut, fake “Save preferences” toast, static “Compact campaign list — Automatic” preference, duplicate imported-workspace action, redundant benchmark notice bar, and unused modal root.
- Moved the CSV report export out of Campaigns so the export controls are centralized in Data & Reports.

## Verification notes and limits

The repeatable Edge smoke run passed all 45 assertions in this audit version, including JavaScript error capture, duplicate-ID checks, and contrast calculations for text, links, primary buttons, warning/success/error states, and control boundaries in both themes. This audit ran on port 8762 as an isolated browser origin. The README procedure uses port 8761.

Controls use native anchors, buttons, inputs, selects, and disclosure elements with visible `:focus-visible` styling. The smoke runner checks their keyboard-capable semantics and the custom file-picker label’s focus/keyboard handler. It does not synthesize a physical Tab/Enter-only session; keyboard activation relies on browser-native semantics.

Imported CSVs remain descriptive and do not use benchmark recommendations. Advertising account changes and live platform integrations are not present.
