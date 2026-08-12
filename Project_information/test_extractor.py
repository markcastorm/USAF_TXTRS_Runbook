"""
test_extractor.py — Standalone table extraction tester for USAF_TXTRS sample PDFs.

Usage:
    python test_extractor.py                          # process all sample PDFs
    python test_extractor.py path/to/file.pdf         # process single PDF

Finds the Asset Allocation table, dumps raw fitz text and tables to .txt files
so we can verify extraction logic before committing to the full pipeline.
"""

import os
import sys
import re
import json

try:
    import fitz  # PyMuPDF
except ImportError:
    sys.exit("PyMuPDF not found: pip install pymupdf")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SAMPLE_DIR = os.path.join(SCRIPT_DIR, 'sample pdfs')
OUT_DIR    = os.path.join(SCRIPT_DIR, 'extraction_tests')

# Keywords that identify the target page
TABLE_KEYWORDS = [
    'asset allocation compliance',
    'asset allocation detail',
    'investment exposure',
    'total fund',
    'global equity',
]
# Require at least 3 to match
TABLE_CONFIRM_MIN = 3

# Row aliases — maps normalised PDF text -> canonical row key
ROW_ALIASES = {
    'investment exposure':                          'TOTALEXPOSURE',
    'global equity':                                'EQUITIES',
    'all country':                                  'DOMESTICEQUITIES',
    'total all country':                            'DOMESTICEQUITIES',
    'usa':                                          'USA_SKIP',
    'non-u.s. developed':                           'DEVELOPEDEQUITIES',
    'non-us developed':                             'DEVELOPEDEQUITIES',
    'emerging markets':                             'EMEQUITIES',
    'private equity':                               'PRIVATEEQUITY',
    'stable value':                                 'STABLEVALUE',
    'government bonds - nominal':                   'GOVERNMENTBONDS',
    'government bonds nominal':                     'GOVERNMENTBONDS',
    'government bonds - real':                      'GOVBONDS_REAL_SKIP',
    'stable value hedge funds':                     'HEDGEFUNDS',
    'hedge funds':                                  'HEDGEFUNDS',
    'absolute return':                              'ABSOLUTERETURN',
    'real return':                                  'REALRETURN',
    'real estate':                                  'REALESTATE',
    'enri':                                         'NATURALRESOURCES',
    'energy, natural resource and inf.':            'NATURALRESOURCES',
    'energy, natural resources and infrastructure': 'NATURALRESOURCES',
    'commodities':                                  'COMMODITIES',
    'risk parity':                                  'RISKPARITY',       # first hit → RISKPARITY, second → RISKPARITYSTRATEGIES
    'net asset allocation':                         'NETASSETALLOCATION',
    'cash equivalents':                             'CASH',
    'cash':                                         'CASH',
    'asset allocation leverage':                    'LEVERAGE',
    'total fund':                                   'TOTAL',
}

ORDERED_KEYS = [
    'TOTALEXPOSURE', 'EQUITIES', 'DOMESTICEQUITIES', 'DEVELOPEDEQUITIES',
    'EMEQUITIES', 'PRIVATEEQUITY', 'STABLEVALUE', 'GOVERNMENTBONDS',
    'HEDGEFUNDS', 'ABSOLUTERETURN', 'REALRETURN', 'REALESTATE',
    'NATURALRESOURCES', 'COMMODITIES', 'RISKPARITY', 'RISKPARITYSTRATEGIES',
    'NETASSETALLOCATION', 'CASH', 'LEVERAGE', 'TOTAL',
]


def _normalise(text):
    return ' '.join(text.lower().split())


def _find_table_page(doc):
    """Return (page_idx, page_text) of the page that contains the AA table."""
    for pg_idx in range(len(doc)):
        text = doc[pg_idx].get_text()
        text_flat = _normalise(text)
        hits = sum(1 for kw in TABLE_KEYWORDS if kw in text_flat)
        if hits >= TABLE_CONFIRM_MIN:
            return pg_idx, text
    return None, None


def _extract_as_of_date(text):
    """Extract 'As of <date>' from the table header text."""
    m = re.search(r'as\s+of\s+([\w\s,]+?\d{4})', text, re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return None


def _extract_table_with_fitz(doc, pg_idx):
    """Use fitz find_tables() to extract structured table data."""
    page = doc[pg_idx]
    tables = page.find_tables()
    if not tables or not tables.tables:
        return None
    # Pick the largest table (most cells)
    best = max(tables.tables, key=lambda t: t.row_count * t.col_count)
    return best.extract()


def _parse_number(s):
    """Parse a numeric string, returning float or None."""
    if not s:
        return None
    clean = s.replace(',', '').replace('%', '').replace('$', '').strip()
    # Handle + prefix and ranges like "50 - 64"
    if ' ' in clean and not clean.replace(' ', '').replace('-', '').replace('.', '').isdigit():
        return None
    clean = clean.lstrip('+')
    if clean in ('--', '-', 'n/a', 'na', '', '···', '…'):
        return None
    try:
        return float(clean)
    except ValueError:
        return None


def _map_rows(raw_table, out_lines):
    """
    Parse the raw fitz table rows and map to our canonical row keys.
    Returns dict: key -> {'level': v, 'actual_alloc': v, 'interim_target': v}
    """
    result = {}
    risk_parity_count = 0

    out_lines.append("\n--- RAW TABLE ROWS ---")
    for row_idx, row in enumerate(raw_table):
        # Normalise all cells
        cells = [c.strip() if c else '' for c in row]
        out_lines.append(f"  Row {row_idx:3d}: {cells}")

    out_lines.append("\n--- ROW MAPPING ---")

    for row in raw_table:
        cells = [c.strip() if c else '' for c in row]
        if not any(cells):
            continue

        label_raw = cells[0] if cells else ''
        # Strip leading bullet / whitespace chars
        label_raw = re.sub(r'^[\s •●•·\-]+', '', label_raw).strip()
        label_norm = _normalise(label_raw)

        if not label_norm:
            continue

        # Special handling for Risk Parity (appears twice)
        if label_norm == 'risk parity':
            risk_parity_count += 1
            key = 'RISKPARITY' if risk_parity_count == 1 else 'RISKPARITYSTRATEGIES'
        else:
            key = ROW_ALIASES.get(label_norm)

        if key is None:
            out_lines.append(f"  UNMAPPED: '{label_raw}' → '{label_norm}'")
            continue
        if key.endswith('_SKIP'):
            out_lines.append(f"  SKIP:     '{label_raw}' → {key}")
            continue

        # Extract numeric values from remaining cells (skip non-numeric)
        nums = []
        for c in cells[1:]:
            if not c:
                continue
            n = _parse_number(c)
            if n is not None:
                nums.append(n)

        # Expected order: level ($M), current_alloc (%), interim_target (%), ...
        level         = nums[0] if len(nums) > 0 else None
        actual_alloc  = nums[1] if len(nums) > 1 else None
        interim_tgt   = nums[2] if len(nums) > 2 else None

        # For Investment Exposure the first cell is '--' (no balance), so:
        # if TOTALEXPOSURE and level looks like a percentage (>50), it's actually actual_alloc
        if key == 'TOTALEXPOSURE' and level is not None and level > 50:
            interim_tgt  = actual_alloc
            actual_alloc = level
            level        = None

        result[key] = {
            'level':         level,
            'actual_alloc':  actual_alloc,
            'interim_target': interim_tgt,
            'raw_nums':      nums[:5],
        }
        out_lines.append(f"  {key:<30s} level={level}, actual%={actual_alloc}, interim_tgt%={interim_tgt}  | raw={nums[:5]}")

    return result


def process_pdf(pdf_path, out_dir):
    pdf_name = os.path.splitext(os.path.basename(pdf_path))[0]
    out_txt  = os.path.join(out_dir, f'{pdf_name}_extraction.txt')

    out_lines = [f"PDF: {pdf_path}", "=" * 80]

    doc = fitz.open(pdf_path)
    out_lines.append(f"Pages: {len(doc)}")

    pg_idx, pg_text = _find_table_page(doc)
    if pg_idx is None:
        out_lines.append("ERROR: Could not find Asset Allocation table page")
        doc.close()
        _save(out_txt, out_lines)
        return None

    out_lines.append(f"Table found on page {pg_idx + 1} (0-idx: {pg_idx})")

    as_of = _extract_as_of_date(pg_text)
    out_lines.append(f"As-of date: {as_of}")

    out_lines.append("\n--- RAW PAGE TEXT (first 3000 chars) ---")
    out_lines.append(pg_text[:3000])

    raw_table = _extract_table_with_fitz(doc, pg_idx)
    doc.close()

    if raw_table is None:
        out_lines.append("\nERROR: fitz find_tables() returned no tables")
        _save(out_txt, out_lines)
        return None

    out_lines.append(f"\nfitz tables: {len(raw_table)} rows extracted")

    mapped = _map_rows(raw_table, out_lines)

    out_lines.append("\n--- FINAL MAPPED DATA ---")
    out_lines.append(f"As-of date: {as_of}")
    for key in ORDERED_KEYS:
        v = mapped.get(key, {})
        out_lines.append(f"  {key:<30s}  level={str(v.get('level')):<12}  actual%={str(v.get('actual_alloc')):<8}  interim_tgt%={v.get('interim_target')}")

    _save(out_txt, out_lines)
    print(f"  → {out_txt}")

    return {'as_of': as_of, 'data': mapped, 'pdf': pdf_path}


def _save(path, lines):
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(str(l) for l in lines))


def main():
    os.makedirs(OUT_DIR, exist_ok=True)

    if len(sys.argv) > 1:
        pdfs = sys.argv[1:]
    else:
        pdfs = sorted(
            os.path.join(SAMPLE_DIR, f)
            for f in os.listdir(SAMPLE_DIR)
            if f.lower().endswith('.pdf')
        )

    if not pdfs:
        print(f"No PDFs found in {SAMPLE_DIR}")
        sys.exit(1)

    print(f"Processing {len(pdfs)} PDFs → {OUT_DIR}\n")
    results = []
    for pdf_path in pdfs:
        print(f"  {os.path.basename(pdf_path)}")
        r = process_pdf(pdf_path, OUT_DIR)
        if r:
            results.append(r)

    # Summary JSON
    summary_path = os.path.join(OUT_DIR, 'summary.json')
    summary = []
    for r in results:
        summary.append({'pdf': os.path.basename(r['pdf']), 'as_of': r['as_of'],
                        'keys_found': list(r['data'].keys())})
    with open(summary_path, 'w') as f:
        json.dump(summary, f, indent=2)

    print(f"\nDone. {len(results)}/{len(pdfs)} extracted. Summary → {summary_path}")


if __name__ == '__main__':
    main()
