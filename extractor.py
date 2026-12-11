"""
extractor.py — PDF table extraction for the USAF_TXTRS pipeline.

Two format strategies auto-detected from branding text on the table page:
  MEKETA (Dec 2025 onwards): fitz.find_tables() fragments; use word-level grouping
  AON    (up to Sep 2025):   fitz.find_tables() returns a clean table

Format detection: 'meketa' in page text -> MEKETA strategy, else -> AON strategy.
"""

import re
from concurrent.futures import ThreadPoolExecutor, as_completed

import fitz

from config import (
    TABLE_KEYWORDS, TABLE_CONFIRM_MIN,
    ROW_ALIASES, ORDERED_KEYS, MONTH_TO_QUARTER,
)


class NoTableFoundError(Exception):
    """
    Raised when the PDF contains no Asset Allocation table page.
    This is expected for general board books (no investment data).
    The orchestrator should treat this as DATA_NOT_AVAILABLE, not a failure.
    """

# ── Constants ──────────────────────────────────────────────────────────────────
_ROW_BAND_TOL = 4   # px: words within 4px vertically are treated as one row

# Tokens that mean "not applicable / no value" — skip them in numeric collection
_NA_TOKENS = frozenset({
    '--', '---', '····', '…',
    '-\xad', '--\xad',          # soft-hyphen variants that appear in AON PDFs
    '···',
})

# Patterns for "as of <date>" (month-name and numeric forms)
_AS_OF_WORD = re.compile(
    r'as\s+of\s+'
    r'((?:January|February|March|April|May|June|July|August|'
    r'September|October|November|December)\s+\d{1,2},?\s+\d{4})',
    re.I,
)
_AS_OF_MDY = re.compile(r'as\s+of\s+(\d{1,2}/\d{1,2}/\d{4})', re.I)

_MONTH_NAMES = {
    'january': 1, 'february': 2, 'march': 3,    'april': 4,
    'may': 5,     'june': 6,     'july': 7,      'august': 8,
    'september': 9, 'october': 10, 'november': 11, 'december': 12,
}


# ── Page search ───────────────────────────────────────────────────────────────

def _score_page(text_lower):
    return sum(1 for kw in TABLE_KEYWORDS if kw in text_lower)


def _find_table_page(doc):
    """
    Return the 0-based index of the Asset Allocation table page.
    Three concurrent threads search bottom-up, middle-out, and top-down
    so that large PDFs with the table near the end are found quickly.
    """
    n = len(doc)
    page_texts = [' '.join(doc[i].get_text().lower().split()) for i in range(n)]

    def search(indices):
        for i in indices:
            # Require an as-of date too: narrative pages (e.g. committee
            # minutes) can hit the keyword threshold without holding the table.
            if (_score_page(page_texts[i]) >= TABLE_CONFIRM_MIN
                    and _parse_as_of(page_texts[i])[0] is not None):
                return i
        return None

    mid = n // 2
    strategies = [
        list(range(n - 1, -1, -1)),                              # bottom-up
        list(range(mid, n)) + list(range(mid - 1, -1, -1)),      # middle-out
        list(range(n)),                                           # top-down
    ]

    found = None
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = {ex.submit(search, s): s for s in strategies}
        for f in as_completed(futs):
            r = f.result()
            if r is not None and (found is None or r < found):
                found = r
    return found


# ── As-of date parsing ────────────────────────────────────────────────────────

def _parse_as_of(text):
    """
    Return (quarter_str, date_raw_str) e.g. ('2025-Q3', 'September 30, 2025').
    Returns (None, None) if not found or unrecognised month.
    """
    for pat in (_AS_OF_WORD, _AS_OF_MDY):
        m = pat.search(text)
        if not m:
            continue
        raw = m.group(1).strip()
        # Numeric M/D/YYYY
        mn = re.match(r'(\d{1,2})/\d{1,2}/(\d{4})', raw)
        if mn:
            month, year = int(mn.group(1)), int(mn.group(2))
        else:
            wm = re.match(
                r'(January|February|March|April|May|June|July|August|'
                r'September|October|November|December)\s+\d{1,2},?\s+(\d{4})',
                raw, re.I,
            )
            if not wm:
                continue
            month = _MONTH_NAMES[wm.group(1).lower()]
            year  = int(wm.group(2))
        q = MONTH_TO_QUARTER.get(month)
        if q:
            return f'{year}-{q}', raw
    return None, None


# ── Format detection ──────────────────────────────────────────────────────────

def _detect_format(page):
    """
    Return 'MEKETA' or 'AON'.

    Primary: branding text on the table page.
    Fallback: if find_tables() produces a complete table (>=12 rows, >=6 cols),
              treat it as AON (table-extraction works).  Otherwise MEKETA
              (word-level extraction).
    """
    text = page.get_text().lower()
    if 'meketa' in text:
        return 'MEKETA'
    if 'aon' in text:
        return 'AON'

    # No branding on this page — inspect find_tables() result size
    tbls = page.find_tables()
    if tbls and tbls.tables:
        largest = max(tbls.tables, key=lambda t: t.row_count)
        if largest.row_count >= 12 and largest.col_count >= 6:
            return 'AON'
    return 'MEKETA'


# ── Numeric helpers ───────────────────────────────────────────────────────────

def _parse_num(s):
    """Parse a numeric string -> float, or None if not parseable."""
    if not s:
        return None
    s = s.strip().replace(',', '').replace('%', '').replace('$', '').lstrip('+')
    # Handle soft hyphens used as em-dashes in AON PDFs
    s = s.replace('\xad', '')
    if not s or s in ('--', '-', 'n/a', 'na', '---'):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _collect_nums(tokens):
    """
    Convert a list of string tokens to numeric floats.
    Skips NA markers, range separators ('-', 'u2013'), and 'Yes'/'No'.
    """
    skip = frozenset({'-', '–', 'Yes', 'No', ''}) | _NA_TOKENS
    out = []
    for v in tokens:
        vs = v.strip()
        if vs in skip:
            continue
        n = _parse_num(vs)
        if n is not None:
            out.append(n)
    return out


# ── MEKETA: word-level extraction ─────────────────────────────────────────────

def _is_numeric_word(word, all_words, idx, in_values):
    """
    Decide whether a word token belongs to the value section (not the label).
    The tricky case is '-': it's a label connector before text ("Bonds - Nominal")
    but a range separator once we're inside the values section ("29.0 - 44.0").
    """
    w = word.strip()
    if not w:
        return False
    if w in _NA_TOKENS or w in ('Yes', 'No'):
        return True
    if w.startswith('$'):
        return True
    if w.endswith('%'):
        return True
    # Pure digit string (e.g. '135,398', '3.8', '-10,749')
    clean = w.replace(',', '')
    if re.match(r'^-?\d+\.?\d*$', clean):
        return True
    # Signed float: +0.5 or -0.1
    if re.match(r'^[+-]\d+\.?\d*$', w):
        return True
    # Lone hyphen / en-dash: separator if already in values;
    # otherwise a label connector if next word starts with a letter.
    if w in ('-', '–'):
        if in_values:
            return True
        nxt = all_words[idx + 1] if idx + 1 < len(all_words) else ''
        return not (nxt and nxt[0].isalpha())
    return False


def _split_label_values(words):
    """Split a flat word list into (label_str, [value_tokens])."""
    label, values = [], []
    in_vals = False
    for i, w in enumerate(words):
        if in_vals:
            values.append(w)
        elif _is_numeric_word(w, words, i, False):
            in_vals = True
            values.append(w)
        else:
            label.append(w)
    return ' '.join(label), values


def _extract_meketa(page):
    """
    Extract (label, nums) rows from a MEKETA-format table page via word grouping.
    Groups words by y-band (4 px tolerance), sorts by x, then splits label/values.
    """
    words_raw = page.get_text("words")   # (x0,y0,x1,y1,text,block,line,word)

    bands = {}
    for w in words_raw:
        x0, y0, text = w[0], w[1], w[4]
        band = round(y0 / _ROW_BAND_TOL) * _ROW_BAND_TOL
        bands.setdefault(band, []).append((x0, text))

    rows = []
    for band in sorted(bands):
        tokens = [t for _, t in sorted(bands[band], key=lambda r: r[0])]
        label, vals = _split_label_values(tokens)
        label = label.strip()
        if not label:
            continue
        nums = _collect_nums(vals)
        rows.append((label, nums))
    return rows


# ── AON: find_tables() extraction ─────────────────────────────────────────────

def _extract_aon(page):
    """
    Extract (label, nums) rows from an AON-format table page via fitz.find_tables().
    Handles multi-line merged cells (common in some AON quarters).

    AON column layout (fixed positions):
      col[0] label | col[1] balance($) | col[2] current(%) |
      col[3] interim policy target(%) | col[4]+ ignored (rel, lt_target, ranges)

    Column-aware parsing: only cols [1],[2],[3] are extracted.
    Blank or NA cells produce None and are omitted from nums, so downstream
    _map_rows() sees only real values and assigns NA correctly.
    """
    tbls = page.find_tables()
    if not tbls or not tbls.tables:
        return []

    tbl = max(tbls.tables, key=lambda t: t.row_count)
    raw = tbl.extract()

    rows = []
    for tbl_row in raw:
        cells = [(c or '') for c in tbl_row]
        if not cells:
            continue

        label_cell = cells[0].strip()
        if not label_cell:
            continue

        # Split multi-line merged cells (e.g. "Cash\nAsset Allocation Leverage")
        label_lines = label_cell.split('\n')
        val_cells   = cells[1:]

        for li, label in enumerate(label_lines):
            label = label.strip()
            if not label:
                continue

            def _cell(col_idx):
                """Return the li-th sub-line of val_cells[col_idx], or ''."""
                if col_idx >= len(val_cells):
                    return ''
                parts = val_cells[col_idx].split('\n')
                return parts[li] if li < len(parts) else ''

            # Only parse the three meaningful columns; ignore col[4]+ (relative,
            # LT target, policy ranges) so stray numbers never pollute level/alloc.
            nums = []
            for s in (_cell(0), _cell(1), _cell(2)):   # balance, current%, interim%
                v = _parse_num(s)
                if v is not None:
                    nums.append(v)

            rows.append((label, nums))

    return rows


# ── Common row mapper ─────────────────────────────────────────────────────────

def _map_rows(raw_rows):
    """
    Map (label, nums) pairs to canonical column keys using ROW_ALIASES.

    Index convention (for rows WITH a balance):
      nums[0] = Level / Balance ($M)
      nums[1] = Actual Allocation (%)
      nums[2] = Target Allocation / Interim Policy Target (%)

    For TOTALEXPOSURE there is no balance cell, so indices shift left by 1:
      nums[0] = Actual Allocation (%)
      nums[1] = Target Allocation (%)

    Returns dict: key -> {'level', 'actual_alloc', 'interim_target'}
    """
    result = {}
    risk_parity_count = 0

    for label, nums in raw_rows:
        label_norm = ' '.join(label.lower().split())
        if not label_norm:
            continue

        if label_norm == 'risk parity':
            risk_parity_count += 1
            key = 'RISKPARITY' if risk_parity_count == 1 else 'RISKPARITYSTRATEGIES'
        else:
            key = ROW_ALIASES.get(label_norm)

        if not key or key == '_SKIP':
            continue

        if key == 'TOTALEXPOSURE':
            level        = None
            actual_alloc = nums[0] if nums else None
            interim_tgt  = nums[1] if len(nums) > 1 else None
        else:
            level        = nums[0] if nums else None
            actual_alloc = nums[1] if len(nums) > 1 else None
            interim_tgt  = nums[2] if len(nums) > 2 else None

        result[key] = {
            'level':          level,
            'actual_alloc':   actual_alloc,
            'interim_target': interim_tgt,
        }

    return result


# ── Public API ────────────────────────────────────────────────────────────────

def extract(pdf_path):
    """
    Extract Asset Allocation table data from a TRS board-book PDF.

    Returns:
        {
            'quarter':    str,   e.g. '2025-Q3'
            'as_of_date': str,   e.g. 'September 30, 2025'
            'data':       dict,  key -> {'level', 'actual_alloc', 'interim_target'}
        }

    Raises ValueError on any unrecoverable failure.
    """
    doc     = fitz.open(pdf_path)
    pg_idx  = _find_table_page(doc)
    if pg_idx is None:
        doc.close()
        raise NoTableFoundError(
            f'No Asset Allocation table found in {pdf_path} — '
            f'likely a general board book with no investment committee data.'
        )

    page      = doc[pg_idx]
    page_text = page.get_text()

    quarter, as_of_date = _parse_as_of(page_text)
    if quarter is None:
        doc.close()
        raise ValueError(f'Could not parse as-of date from page {pg_idx + 1}: {pdf_path}')

    fmt      = _detect_format(page)
    raw_rows = _extract_meketa(page) if fmt == 'MEKETA' else _extract_aon(page)
    doc.close()

    if not raw_rows:
        raise ValueError(f'No rows extracted ({fmt} strategy) from {pdf_path}')

    data = _map_rows(raw_rows)
    if not data:
        raise ValueError(f'Row mapping produced no results for {pdf_path}')

    return {
        'quarter':    quarter,
        'as_of_date': as_of_date,
        'data':       data,
    }
