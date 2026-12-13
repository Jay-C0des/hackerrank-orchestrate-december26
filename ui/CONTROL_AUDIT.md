# AdWise interactive control audit

Scope: the current three destination interface. Controls below are checked in the browser runner at `ui/smoke_test.html`; desktop was run at 1280px and mobile at 390px.

| Visible control | Action | Verification |
|---|---|---|
| AdWise logo | Return to Overview | Pass: destination and logo asset load checked. |
| Overview, Campaigns, Data & Reports links | Navigate to the selected page | Pass: all three destinations checked; active navigation is mapped for detail views. |
| Mobile menu | Open/close the sidebar; selecting a destination closes it | Pass: desktop collapse and 390px open/close behavior checked; `aria-expanded` stays in sync. |
| Header theme button | Toggle Light/Dark; save theme preference in localStorage | Pass: both palettes and persistence across refresh checked. |
| Overview "Review recommendations" | Open the attention-filtered Campaigns list | Pass: attention filter and reset action checked. |
| Overview "View all campaigns requiring attention" / "Show fewer" | Expand/collapse the prioritized action list | Pass: three items maximum initially; both actions checked. |
| Overview "Review campaign" | Open that campaign recommendation | Pass: campaign and detail route checked. |
| Campaign search | Filter by campaign or client name while remaining visible | Pass: search and resulting campaign detail checked. |
| Campaign "Filters" disclosure | Reveal secondary filters | Pass: collapsed by default. |
| Client and objective selects | Filter the campaign list | Pass: both selections exercised. |
| Sort select | Sort by name or budget/spend | Pass: order mode changes and remains selected after rerender. |
| Attention-only "Show all campaigns" | Clear the attention filter | Pass: filter reset checked. |
| Campaign name / "View recommendation" link | Open the recommendation for that campaign | Pass: latest cutoff defaults by `as_of`; alternate cutoff remains selectable. |
| Client name link | Open the client detail view | Pass: associated campaigns and available metrics render; no client record is fabricated. |
| Client detail "Back to Campaigns" and campaign links | Return to Campaigns or open an associated campaign | Pass: links use the retained Campaigns destination and campaign-detail route. |
| Campaign detail "Back to campaigns" | Return to the campaign list | Pass: native anchor and page route retained. |
| Decision date select | Select a different campaign decision cutoff | Pass: latest `as_of` default and manual selection checked. |
| "View supporting evidence" disclosure | Inspect metric records, evidence refs, creative notes, comparisons, placements, and IDs | Pass: one collapsed evidence section opens; IDs remain inside it. |
| Data & Reports workspace select | Switch between Benchmark and Imported Data | Pass: both directions checked; no second workspace switch control remains. Imported Data is disabled before a CSV exists, with the reason in its option label. |
| CSV picker | Select a `.csv` for validation and preview | Pass: automatic client/campaign field match, malformed-row rejection, 5 MB picker rejection, and 20,000-row API rejection checked. |
| "Review column mapping" disclosure and mapping selects | Review or correct detected field matches | Pass: client auto-map and clearing/restoring a mapping are checked; selections are native, label-associated controls. |
| "Confirm import" / "Cancel" | Save validated rows to IndexedDB / discard the preview | Pass: confirmation, preview cancellation, client grouping, and retained campaign rows after refresh checked. |
| "Clear imported data" | Delete the current imported workspace | Pass: cancel preserves the import; confirmation clears it and returns to Benchmark. |
| Campaign summary / detailed report export | Download a CSV for the selected workspace | Pass: both exports checked in Benchmark and Imported Data. Download toast follows Blob creation and link activation. |
| Benchmark / imported workspace labels and mode chip | Identify the selected dataset | Pass: mode changes checked. These are status text, not controls. |

## Contrast and keyboard checks

The browser smoke runner calculates WCAG contrast from computed colors in Light and Dark for body text, secondary and muted text, active navigation, links, primary and hover colors, icon tokens, success/warning/error badges, input text and placeholder, select controls, table headers, focus color, and control boundaries. It requires 4.5:1 for normal text and 3:1 for boundaries and focus. The smoke passes in both themes.

Native anchors, buttons, inputs, selects, and disclosure summaries are checked for keyboard-capable semantics. A focused header control is checked for a visible focus outline. The runner does not simulate a complete physical Tab/Enter-only session; native keyboard order itself remains browser-managed.

## Browser and backend results

- Desktop Chrome headless: 57 assertions passed, 0 failed; no uncaught browser errors.
- Mobile Chrome headless at 390px: 58 assertions passed, 0 failed; mobile menu and horizontal overflow checked.
- Backend suite: 61 tests passed.
- One-case CLI scratch run: one row written, no fallback or errors.
- Evaluator and output verifier: 500 rows, 478 PASS, 22 WARN for held-back budgets, 0 FAIL.
- `output.csv` remained unchanged (SHA-256 `96460A60DACDFB1F43343FCE710E82F591682FC2871205F7AC3F29F230BB1BF2`).

No advertising account integrations or direct budget changes are available. Imported CSVs remain descriptive and never use benchmark recommendations.
