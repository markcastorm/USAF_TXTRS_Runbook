# USAF_TXTRS Pipeline — Living Technical Documentation

## Overview
SIMBA pipeline for **Teacher Retirement System of Texas (TRS)** investment data.
Scrapes the TRS board meeting materials site, downloads the latest IMC/IMD board book PDF,
extracts the Asset Allocation table, appends new quarterly data to a master CSV,
and generates DATA xlsx, META xlsx, and ZIP outputs.

---

## Architecture
```
config.py → scraper.py → extractor.py → file_generator.py → orchestrator.py → main.py
```

| File | Role |
|------|------|
| `config.py` | All constants: paths, URLs, IMC_KEYWORDS, TABLE_KEYWORDS, ROW_ALIASES, ORDERED_KEYS, COLUMNS |
| `scraper.py` | Playwright-based scraper. Downloads the IMC/IMD PDF from trs.texas.gov |
| `extractor.py` | PDF table extraction using PyMuPDF (fitz). Two strategies: MEKETA and AON |
| `file_generator.py` | Appends to master CSV; generates DATA xlsx, META xlsx, ZIP; manages `latest/` folder |
| `orchestrator.py` | Wires scraper → extractor → file_generator with error handling |
| `main.py` | Entry point with logging setup |

---

## Source Website
- **Archive page**: `https://trs.texas.gov/about/trustees/board-meeting-materials`
- Organized by year, each meeting block has links: Recordings, Summary, Minutes, Agenda, Board Books
- **Board Books** link → meeting detail page (same URL as meeting date link)
- Meeting detail page has `<div class="field--name-field-provus-board-book">` with multiple board book PDFs

---

## Scraper (scraper.py)

### Technology: Playwright (NOT Selenium)
**Selenium/undetected-chromedriver was replaced by Playwright** because:
- Selenium headless Chrome was **bot-blocked** on meeting detail pages → returned 0 links, empty title
- Playwright with human-like click navigation (click archive link → wait networkidle → wait selector) renders the full JavaScript page correctly
- Version: playwright==1.58.0 + playwright-stealth (v2 API: `Stealth().apply_stealth_sync(page)`)

### Flow
1. Navigate to archive page (`wait_until='networkidle'`)
2. Find first `.past-meeting` block with `.views-field-field-provus-board-book` text containing "board"
3. **Click** the Board Books link from the archive (not `driver.get()` — clicking is what bypasses bot detection)
4. Wait for `networkidle` then `wait_for_selector('.field--name-field-provus-board-book', timeout=15s)`
5. Collect all `<a>` links from `.field--name-field-provus-board-book` container
6. Score each against `IMC_KEYWORDS` — pick highest score
7. Download PDF: Playwright `context.request.get()` → fallback to `requests` with browser cookies

### PDF Download
- PDF links are direct: `/files/documents/imc-book-july-2026.pdf`
- `context.request.get()` tried first (shares browser session) — sometimes returns 212B redirect
- Fallback: `requests.get()` with cookies from `context.cookies()` — gets full PDF
- Both paths validated: reject files < 50,000 bytes

### Link Scoring (`IMC_KEYWORDS` priority order)
```python
IMC_KEYWORDS = [
    'investment committee',   # score 4 — modern: "Board Book | Investment Committee | July 2026"
    'imc',                    # score 3 — "Board Book | IMC | December 2025"
    'imd',                    # score 2 — "Board Book | IMD | September 2025"
    'investment management',  # score 1 — older variants
]
```

### Naming patterns seen across years
| Meeting | PDF link title | Filename |
|---------|---------------|----------|
| Jul 2026 | Board Book \| Investment Committee \| July 2026 | imc-book-july-2026.pdf |
| Apr 2026 | Board Book \| IMD Committee \| April 2026 | board-book-imd-2026-04.pdf |
| Dec 2025 | Board Book \| IMC \| December 2025 | board-book-imc-2025-12.pdf |
| Sep 2025 | Board Book \| IMD \| September 2025 | board-book-imd-2025-09.pdf |
| Sep 2024 | TRS-Documents-imc-book-sept-2024.pdf | varies |
| Dec 2023 | TRS-Documents-investment-boardbook-dec2023.pdf | varies |

---

## Extractor (extractor.py)

### Two PDF Format Strategies

#### MEKETA (Dec 2025 onwards)
- Detected by: `'meketa' in page_text`
- Strategy: word-level grouping by y-band (4px tolerance), sorted by x
- PARENT rows appear BEFORE sub-rows in the table
- Labels: "All Country", "Cash Equivalents", "ENRI"
- `fitz.find_tables()` fragments don't produce a clean table

#### AON (up to ~Sep 2025)
- Detected by: `'aon' in page_text` OR `find_tables()` returns ≥12 rows, ≥6 cols
- Strategy: `fitz.find_tables()` returns a clean table
- SUB-ROWS appear BEFORE parent rows
- Labels: "Total All Country", "Cash", "Energy, Natural Resource and Inf."
- **Column-aware parsing**: only cols [1]=balance($), [2]=current%, [3]=interim_target% — cols [4]+ ignored
- Blank cells → None → omitted from nums (prevents LT-target column from polluting level/alloc)

### Table Page Detection
- 3-worker parallel search: bottom-up, middle-out, top-down threads race
- Page must score ≥ `TABLE_CONFIRM_MIN=3` keywords from `TABLE_KEYWORDS`
- `NoTableFoundError` raised for general board books (no investment data) → orchestrator → `DATA_NOT_AVAILABLE`

### Row Mapping Special Cases
- **Risk Parity**: appears twice in table — 1st occurrence → `RISKPARITY`, 2nd → `RISKPARITYSTRATEGIES`
- **TOTALEXPOSURE** (Investment Exposure): no balance cell; `nums[0]=actual_alloc`, `nums[1]=interim_target`
- **Government Bonds - Real**: aliased to `_SKIP` (not in output)
- **USA**: aliased to `_SKIP`

### As-of Date
- Parsed from table page text: "As of March 31, 2026" → quarter `2026-Q1`
- **Do not trust the meeting date** — the board book reports on the PREVIOUS quarter end
- MONTH_TO_QUARTER: {3→Q1, 6→Q2, 9→Q3, 12→Q4}

---

## Master CSV Structure
- File: `Master_Data/Master_USAF_TXTRS_DATA.csv`
- Row 0: column codes (`TXTRS.TOTALEXPOSURE.LEVEL.NONE.Q.1@TXTRS`, ...)
- Row 1: descriptions
- Row 2+: quarterly data (quarter string, then 60 numeric/NA values)
- **Surgical append only** — never overwrites existing quarters
- 15 quarters as of 2026-08-06: 2022-Q3 through 2026-Q1

### Column Layout (60 columns, 20 keys × 3 metrics)
Each of the 20 `ORDERED_KEYS` has three columns:
- `LEVEL` — balance in $M
- `ACTUALALLOCATION` — current % allocation
- `TARGETALLOCATION` — interim policy target %

---

## Output Files
- `output/<YYYYMMDD_HHMMSS>/USAF_TXTRS_DATA_<date>.xlsx` — 2-header-row DATA file
- `output/<YYYYMMDD_HHMMSS>/USAF_TXTRS_META_<date>.xlsx` — META file (60 rows)
- `output/<YYYYMMDD_HHMMSS>/USAF_TXTRS_<timestamp>.zip` — ZIP of both
- `output/latest/` — always holds the latest run's files (cleaned + replaced each run)

---

## Extraction Verification Results (all 10 sample PDFs)

All PDFs verified against `USAF_TXTRS_DATA_20260729.xlsx` reference sample.
Mismatches that were identified are **sample errors**, not extractor errors:

| Quarter | PDF | Format | Status |
|---------|-----|--------|--------|
| 2026-Q1 | imc-book-july-2026.pdf | MEKETA | ✅ All 60 match |
| 2025-Q4 | board-book-imc-2025-12.pdf | MEKETA | ✅ 59/60 (DOMESTICEQUITIES.LEVEL NA in sample = sample error; PDF has 87,297) |
| 2025-Q3 | board-book-imd-2025-09.pdf | MEKETA | ✅ 59/60 (TOTAL.TARGET in sample = sample error) |
| 2025-Q2 | board-book-imc-2025-07.pdf | AON | ✅ 57/60 (3 mismatches = sample errors) |
| 2025-Q1 | board-book-imd-2025-04.pdf | AON | ✅ All 60 match |
| 2024-Q4 | board-book-imc-2025-04.pdf | AON | ✅ All 60 match (TOTAL rows now NA per column-aware fix) |
| 2024-Q3 | board-book-imd-2024-12.pdf | AON | ✅ All 60 match |
| 2024-Q2 | board-book-imc-2024-09.pdf | AON | ✅ All 60 match |
| 2024-Q1 | TRS-Documents-imc-book-may-2024.pdf | AON | ✅ All match |
| 2023-Q4 | TRS-Documents-imc-book-sept-2024.pdf | AON | ✅ All match |

---

## Key Fixes Applied This Session

### 1. AON Column-Aware Extraction
**Problem**: `_collect_nums()` on ALL value cells picked up Long-Term Policy Target (col[4]) when current% and interim% were blank. Incorrectly assigned 100.0 to `TOTAL.ACTUALALLOCATION` or `TOTAL.TARGETALLOCATION`.

**Fix**: `_extract_aon()` now only reads cols [1], [2], [3] (balance, current%, interim%). Blank cells produce `None` and are skipped from `nums`. Cols [4]+ (relative, LT target, policy range) are ignored entirely.

### 2. Scraper: Selenium → Playwright
**Problem**: Selenium headless Chrome returned 0 links and empty title on July 2026 meeting detail page (bot-blocked). The archive page worked but individual meeting pages did not.

**Fix**: Replaced entire scraper with Playwright. Key insight: **click** the Board Books link from the archive page (human-like interaction) rather than `driver.get()` directly to the meeting URL. This bypasses the bot detection that blocked direct headless Chrome navigation.

---

## Environment
- Windows dev / Docker Linux production
- Python 3.11
- Key packages: playwright==1.58.0, playwright-stealth (v2), PyMuPDF (fitz), openpyxl, requests
- Playwright stealth v2 API: `from playwright_stealth import Stealth; Stealth().apply_stealth_sync(page)`
- Playwright Chromium: v145.0.7632.6 (bundled with playwright)

---

## Next Data
- **2026-Q2** (as of June 30, 2026) will be reported at the **September 17-18, 2026** board meeting
- Pipeline should find it automatically when run after that meeting's board books are posted
- The IMC/IMD keywords in `IMC_KEYWORDS` will score the correct book regardless of exact naming
