# DQM revamp: contract-aligned pages

This branch replaces the tool's content (the pages after a case is loaded) with the design agreed in
the "Acorn DQM" canvas. The setup is unchanged: the landing page with the case tiles, the partner
configuration, the SurveyCTO credentials and data fetch, the dev-mode Excel upload and the shared
per-partner data cache all work as before.

## What changed for users

After "Fetch GT + DQ Data" the app loads the GT form **and** the DQ form, runs every check once
(the official quality report logic and the vegetation checks), and shows these pages:

| Page | What it shows |
|---|---|
| Case result | Case validity, DQ pass rate, payment factor, and "What to fix first" cards |
| Subplot & plot validity | Rule failures, plots per enumerator (expandable to subplots), the subplot map with key search and a coverage-only filter, CSV export of the validity errors |
| Vegetation checks | Findings per enumerator, measurement methods to confirm, the QC report checks (missing subplots, reverted answers, high density, unclassified species), and the **flagged trees with the daily review** |
| DQ vs GT results | The five criteria per DQ-checked plot, expandable to the species-by-species detail; DQ plots that could not be matched |
| Batches & sampling | The 1-in-5 sampling rule per enumerator and the status of every batch |
| How the case is judged | What each page checks and which survey fields it uses |

The sidebar filters (enumerator, collection dates) apply to every page. Batches and sampling follow
the enumerator filter only, because batches are sequences of plots.

### Daily review of flagged trees

On "Vegetation checks", each flagged tree has a "Genuine problem" tick box:

1. The table opens on "Not yet reviewed", so each day only new flags are shown.
2. Tick the trees that are genuine problems, then press "Save review and download the N ticked trees".
   Every tree in the table is saved (ticked = genuine problem, the rest = checked, fine) and the
   clarifications sheet downloaded holds only the trees just ticked. On a day with nothing to send,
   "Mark the N trees shown as checked" saves without a download.
3. Use the Review filter to see reviewed trees; changing a tick there saves straight away. Under
   "Reviewed: genuine problem", "Download all N genuine problems" gives the full list again.
4. The clarifications sheet (.xlsx, README + GT sheets, `dqm/correction_sheet.py`) has one row per
   flagged value. "Flagged because" says why the tool flagged it; "Correct Value", "Type of error" and
   "Explanation" are left blank for the partner.

Decisions are saved per tree key and per set of flags (`dqm/review.py`), so they survive new data and
new sessions, and a tree that gets a new flag shows up as "not yet reviewed" again.

**Where decisions are stored:** add a `[connections.reviews]` section to `.streamlit/secrets.toml`
(see `secrets.toml.example`) to use a shared database such as Postgres. Without it the app uses a
local SQLite file, `data/reviews.db` (or `DQM_REVIEW_DB`), which persists as long as the app's disk
does (in Docker: the mounted volume).

### Simulate corrections (DQ vs GT)

On "DQ vs GT results", filled-in clarifications sheets can be uploaded. The correct values are put
into a copy of the GT data and the DQ comparison runs again (`dqm/corrections.py`); a switch shows
the page "As collected" or "With corrections", and changed numbers say what they were. Only the
uploader sees it, only while the page is open, and nothing is saved: the case result keeps using
the data as collected. Rows that cannot be used (key not found, correct value not a number, year
planted) are listed. The subplot geometry is reused, so a run takes a few seconds (the first one per
loaded case also builds the geometry, about 7 s for Kenya and 13 s for Uganda).

## Code layout

```
app.py                 router: landing page, partner config, sidebar (navigation, filters,
                       "Data connection" panel with the original credentials/fetch code), runs the checks
views/                 one file per page (st.navigation)
dqm/official_v23.py    dq_quality_report v2.3, unchanged checks, reading in-memory sheets instead of
                       Excel paths (+ cached UTM transforms: same results, ~10x faster)
dqm/sheets.py          tool sheets -> the export's sheet layout the checks expect
dqm/model.py           runs everything once and returns the case model (plain dict, cached per partner)
dqm/logic.py           page values from the model + filters (no Streamlit)
dqm/review.py          review decisions (st.connection "sql")
dqm/maps.py            the folium subplot map
dqm/ui.py, templates/  styles and Jinja templates matching the design (rendered with st.html)
```

The old pages (`pages/_*.py`) are removed; they are in the git history.

## Checked against

The case model was compared with the numbers in the design canvas for the Solidaridad Kenya and
Uganda February 2026 exports (identical, apart from one Uganda tree on an exact threshold boundary
and rounding of a few near-zero per-species basal areas). The SurveyCTO API path could not be tested
without credentials; the API's text values are converted to numbers and dates before the checks run,
and a run on an all-text copy of the Kenya export gives identical results.
