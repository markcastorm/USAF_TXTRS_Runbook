# USAF\_TXTRS — TRS Texas Investment Data Pipeline

Automated SIMBA pipeline for the **Teacher Retirement System of Texas (TRS)**.

Scrapes the TRS board meeting materials website, downloads the latest IMC/IMD
board book PDF, extracts the Asset Allocation table, appends new quarterly data
to a master CSV, and produces DATA xlsx, META xlsx, and ZIP outputs.

---

## Table of Contents

1. [Quick Start](#quick-start)
2. [Architecture](#architecture)
3. [How It Works](#how-it-works)
4. [Configuration](#configuration)
5. [Output Files](#output-files)
6. [Master CSV Structure](#master-csv-structure)
7. [PDF Extraction Strategies](#pdf-extraction-strategies)
8. [Backfill & Gap Detection](#backfill--gap-detection)
9. [Installation](#installation)
10. [Troubleshooting](#troubleshooting)

---

## Quick Start

```bash
# Run the pipeline — gets latest data, auto-backfills if behind
python main.py

# Force a full archive scan (rarely needed)
python main.py --backfill
```

That's it. The pipeline handles everything automatically.

---

## Architecture

```
config.py → scraper.py → extractor.py → file_generator.py → orchestrator.py → main.py
```

| File | Role |
|---|---|
| `config.py` | All constants — paths, URLs, keywords, column definitions, row aliases |
| `scraper.py` | Playwright-based scraper — downloads the IMC/IMD board book PDF |
| `extractor.py` | PDF table extraction using PyMuPDF (fitz) — two format strategies |
| `file_generator.py` | Appends to master CSV, generates DATA xlsx, META xlsx, ZIP |
| `orchestrator.py` | Wires scraper → extractor → file_generator with gap detection |
| `main.py` | Entry point |

---

## How It Works

### Step 1 — Scrape

The pipeline navigates to the TRS board meeting archive:

```
https://trs.texas.gov/about/trustees/board-meeting-materials
```

It finds the most recent past meeting that has a **Board Books** link, clicks
through to the meeting detail page, and scores each board book PDF against
`IMC_KEYWORDS` to find the Investment Committee / Investment Management Division
book. The PDF is downloaded to `downloads/<timestamp>/`.

**Why Playwright?** Selenium headless Chrome was bot-blocked on meeting detail
pages. Playwright with human-like click navigation (click archive link → wait
networkidle → wait selector) renders the full JavaScript page correctly.

**PDF download strategy (4-method waterfall):**

TRS board-book links use `target="_blank"` — Chrome opens them in its inline
PDF viewer, not a download dialog, so a raw `link.click()` never triggers a
download event. Four methods are tried in order:

1. **JS-forced download** — inject `<a download>` element and click it. The
   `download` attribute on a same-origin `<a>` overrides `target="_blank"` and
   forces a real browser download that `page.expect_download()` captures.
2. **New-tab capture** — `context.expect_page()` intercepts the new tab that
   opens, grabs its URL, closes the tab, then fetches via `context.request.get()`
   with a `Referer` header.
3. **API with Referer** — direct `context.request.get()` with `Referer: <meeting-url>`
   and `Accept: application/pdf` headers (bare requests were CDN-blocked).
4. **`requests` with browser cookies** — last-resort plain HTTP download using
   cookies copied from the Playwright context.

### Step 2 — Extract

PyMuPDF (`fitz`) locates the Asset Allocation table inside the PDF. Two
extraction strategies handle the two PDF formats seen across reporting years:

- **MEKETA** (Dec 2025 onwards) — word-level grouping by y-band
- **AON** (up to Sep 2025) — `fitz.find_tables()` with column-aware parsing

The "as of" date is parsed from the page text (e.g. `As of March 31, 2026`) to
determine the quarter. **The meeting date is not used** — board books always
report the previous quarter end.

### Step 3 — Gap Detection (auto-backfill)

After extracting the latest PDF the pipeline compares the extracted quarter
against the last quarter in the master CSV:

| Situation | Result |
|---|---|
| Quarter already in master | Regenerates outputs, no master change |
| One quarter ahead (normal) | Appends and generates outputs |
| Two or more quarters behind | **Auto-triggers full backfill** |

When backfill is triggered the scraper scans **all** past meetings on the
archive, downloads only the PDFs for missing quarters, extracts each one, and
appends them in chronological order before generating a single output set.

### Step 4 — Generate Outputs

- Appends the new quarter row(s) to `Master_Data/Master_USAF_TXTRS_DATA.csv`
- Writes `USAF_TXTRS_DATA_<date>.xlsx` (DATA file — 2 header rows + all quarters)
- Writes `USAF_TXTRS_META_<date>.xlsx` (META file — 60 rows, one per column)
- Writes `USAF_TXTRS_<timestamp>.zip` (both xlsx files)
- Copies everything to `output/latest/` (always the most recent run)

---

## Configuration

All settings live in `config.py`. The ones you might need to adjust:

| Setting | Default | Description |
|---|---|---|
| `HEADLESS_MODE` | `True` | Set `False` to watch the browser during scraping |
| `TARGET_DATE` | `None` | Force a specific year (`'2025'`) or quarter (`'2025-Q2'`) |
| `BASE_URL` | TRS archive URL | Source website — do not change |
| `IMC_KEYWORDS` | see below | Keywords for scoring board book PDFs |

### IMC_KEYWORDS priority order

```python
IMC_KEYWORDS = [
    'investment committee',   # score 4 — "Board Book | Investment Committee | July 2026"
    'imc',                    # score 3 — "Board Book | IMC | December 2025"
    'imd',                    # score 2 — "Board Book | IMD | September 2025"
    'investment management',  # score 1 — older variants
]
```

### Column order (ORDERED_KEYS)

The 20 output keys in their fixed order:

```
TOTALEXPOSURE · DOMESTICEQUITIES · DEVELOPEDEQUITIES · EMEQUITIES · PRIVATEEQUITY
EQUITIES · GOVERNMENTBONDS · HEDGEFUNDS · ABSOLUTERETURN · STABLEVALUE
REALESTATE · NATURALRESOURCES · COMMODITIES · REALRETURN · RISKPARITY
RISKPARITYSTRATEGIES · CASH · LEVERAGE · NETASSETALLOCATION · TOTAL
```

---

## Output Files

### DATA xlsx (`USAF_TXTRS_DATA_<YYYYMMDD>.xlsx`)

Two header rows followed by quarterly data:

| Row | Content |
|---|---|
| 1 | Column codes — e.g. `TXTRS.DOMESTICEQUITIES.LEVEL.NONE.Q.1@TXTRS` |
| 2 | Descriptions — e.g. `TXTRS, Domestic Equities, Level, None` |
| 3+ | Quarterly data rows — quarter string then 60 values |

**60 columns = 20 keys × 3 metrics**, grouped by metric:

- Columns 1–20: `LEVEL` (balance in $M, comma-formatted: `84,886`)
- Columns 21–40: `ACTUALALLOCATION` (current % allocation)
- Columns 41–60: `TARGETALLOCATION` (interim policy target %)

Missing values are written as `NA`.

### META xlsx (`USAF_TXTRS_META_<YYYYMMDD>.xlsx`)

One row per output column (60 rows). Columns:

```
CODE · CODE_MNEMONIC · DESCRIPTION · FREQUENCY · MULTIPLIER · AGGREGATION_TYPE
UNIT_TYPE · DATA_TYPE · DATA_UNIT · SEASONALLY_ADJUSTED · ANNUALIZED
PROVIDER_MEASURE_URL · PROVIDER · SOURCE · SOURCE_DESCRIPTION · COUNTRY · DATASET
```

LEVEL columns have `UNIT_TYPE=LEVEL`, `DATA_UNIT=USD_M`.
Allocation columns have `UNIT_TYPE=PERCENT`, `DATA_UNIT=PERCENT`.

### output/latest/

Always contains the files from the most recent run. Safe to reference as a
stable pointer to the current output.

---

## Master CSV Structure

`Master_Data/Master_USAF_TXTRS_DATA.csv`

```
Row 0:  column codes  (TXTRS.TOTALEXPOSURE.LEVEL.NONE.Q.1@TXTRS, ...)
Row 1:  descriptions  (TXTRS, Total Exposure, Level, None, ...)
Row 2+: quarterly data (2022-Q3, NA, 26488, ...)
```

- **Never manually edited** — the pipeline manages all appends
- **Surgical append only** — existing rows are never overwritten
- **Chronologically sorted** on every write
- LEVEL values stored with thousands separators (`84,886`) for uniformity
- Currently holds data from **2022-Q3 through 2026-Q2** (16 quarters)

---

## PDF Extraction Strategies

### MEKETA format (Dec 2025 onwards)

Detected by `'meketa' in page_text`.

- Strategy: word-level grouping by y-band (4 px tolerance), sorted by x-coordinate
- Parent rows appear **before** sub-rows in the table
- Labels: "All Country", "Cash Equivalents", "ENRI"
- `fitz.find_tables()` fragments don't produce a clean table for this format

### AON format (up to Sep 2025)

Detected by `'aon' in page_text` OR `find_tables()` returns ≥12 rows, ≥6 cols.

- Strategy: `fitz.find_tables()` produces a clean table
- Sub-rows appear **before** parent rows
- Labels: "Total All Country", "Cash", "Energy, Natural Resource and Inf."
- **Column-aware**: only cols [1]=balance, [2]=current%, [3]=interim_target%
- Cols [4]+ (relative allocation, LT target, policy range) are ignored

### Table page detection

Three worker threads race (bottom-up, middle-out, top-down) to find the page.
A page must score ≥ 3 matches from `TABLE_KEYWORDS` to be confirmed:

```python
TABLE_KEYWORDS = [
    'asset allocation compliance',
    'asset allocation detail',
    'investment exposure',
    'total fund',
    'global equity',
]
```

### Special row handling

| PDF label | Maps to | Notes |
|---|---|---|
| Investment Exposure | `TOTALEXPOSURE` | No balance cell; nums[0]=alloc, nums[1]=target |
| Risk Parity (1st) | `RISKPARITY` | Appears twice in table |
| Risk Parity (2nd) | `RISKPARITYSTRATEGIES` | Promoted on second occurrence |
| Government Bonds - Real | `_SKIP` | Not in output |
| USA | `_SKIP` | Sub-row of All Country — not in output |

---

## Backfill & Gap Detection

The pipeline detects gaps automatically — you only ever run:

```bash
python main.py
```

**Normal flow (gap = 0 or 1 quarter):**

1. Download latest meeting PDF
2. Extract quarter
3. If already in master → regenerate outputs only
4. If 1 quarter ahead → append + generate outputs

**Auto-backfill (gap ≥ 2 quarters):**

1. Download latest meeting PDF → extract → detect gap
2. Log: `Gap detected: master ends at 2024-Q4, latest data is 2026-Q1 (4 quarter(s) missing)`
3. Open full archive scan: visit all past meetings not already covered
4. Year-skip optimisation: if master has both Q3 and Q4 of year Y, skip all year-Y meetings
5. For each gap meeting: navigate → click PDF link → download → extract → append
6. Generate one output set covering all quarters

**Manual backfill override:**

```bash
python main.py --backfill
```

Forces a full archive scan regardless of gap size. Useful after restoring the
master from backup or when you suspect the archive has changed.

---

## Installation

### Requirements

```
Python 3.11+
playwright==1.58.0
playwright-stealth
PyMuPDF (fitz)
openpyxl
pandas
requests
urllib3
```

### Install

```bash
pip install playwright==1.58.0 playwright-stealth pymupdf openpyxl pandas requests

# Install Playwright's Chromium browser
playwright install chromium
```

### Directory structure expected

```
USAF_TXTRS_Runbook/
├── config.py
├── scraper.py
├── extractor.py
├── file_generator.py
├── orchestrator.py
├── main.py
├── Master_Data/
│   └── Master_USAF_TXTRS_DATA.csv
├── downloads/          ← created automatically
└── output/             ← created automatically
    └── latest/         ← always mirrors the most recent run
```

---

## Troubleshooting

**No board-book links found on meeting page**
The meeting detail page failed to render. Set `HEADLESS_MODE = False` in
`config.py` to watch the browser and diagnose.

**PDF too small (< 50 KB)**
The download returned a redirect or HTML page. The pipeline automatically tries
four methods: JS-forced `<a download>` → new-tab capture + API fetch → API with
Referer header → `requests` with browser cookies. If all four fail, the server
may be temporarily blocking downloads — retry after a few minutes or download
the PDF manually and run the manual processing script.

**`NoTableFoundError`**
The PDF is a general board book with no Asset Allocation table (e.g. a Benefits
or Governance committee book). This is expected for non-investment meetings and
is handled gracefully — the pipeline skips that PDF and moves on.

**Quarter already in master**
Not an error. The pipeline regenerates the output files but does not overwrite
the existing master row.

**Wrong quarter extracted**
The "as of" date is read from the PDF text, not the meeting date. If the PDF
text is unusual, check the extractor logs for the raw date string found.

---

## Next Data

**2026-Q3** (as of September 30, 2026) will be reported at the **December 2026**
board meeting. Run `python main.py` after that meeting's board books are posted
and the pipeline will find and process it automatically.
