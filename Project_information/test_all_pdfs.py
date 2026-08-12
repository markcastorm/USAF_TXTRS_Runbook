"""
test_all_pdfs.py — Run the real extractor.py against every sample PDF.

Usage:
    python test_all_pdfs.py              # all PDFs in sample pdfs/
    python test_all_pdfs.py <pdf_path>   # single PDF

Prints a table of results and saves per-PDF detail files.
"""

import os
import sys

# Make the parent directory importable (extractor.py, config.py live there)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import extractor
from extractor import NoTableFoundError
from config import ORDERED_KEYS

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SAMPLE_DIR = os.path.join(SCRIPT_DIR, 'sample pdfs')
OUT_DIR    = os.path.join(SCRIPT_DIR, 'extraction_results')
os.makedirs(OUT_DIR, exist_ok=True)

# Known ground-truth values for spot-checking (from master CSV / information.txt)
SPOT_CHECK = {
    '2026-Q1': {'EQUITIES': {'actual_alloc': 56.7, 'interim_target': 58.6}},
    '2025-Q3': {'EQUITIES': {'actual_alloc': 59.0, 'interim_target': 58.8}},
    '2025-Q2': {'EQUITIES': {'actual_alloc': 58.3, 'interim_target': 58.2}},
    '2024-Q4': {'EQUITIES': {'actual_alloc': 57.0, 'interim_target': 58.3}},
    '2023-Q4': {'EQUITIES': {'actual_alloc': 53.0, 'interim_target': 54.2}},
    '2024-Q2': {'EQUITIES': {'actual_alloc': 54.1, 'interim_target': 54.9}},
}


def process(pdf_path):
    pdf_name = os.path.splitext(os.path.basename(pdf_path))[0]
    lines = [f'PDF: {pdf_path}', '=' * 80]

    try:
        result = extractor.extract(pdf_path)
    except NoTableFoundError as e:
        lines.append(f'DATA_NOT_AVAILABLE: {e}')
        _save(os.path.join(OUT_DIR, f'{pdf_name}.txt'), lines)
        return 'NO_TABLE', 'NO_TABLE'
    except Exception as e:
        lines.append(f'ERROR: {e}')
        _save(os.path.join(OUT_DIR, f'{pdf_name}.txt'), lines)
        return None, str(e)

    q   = result['quarter']
    aod = result['as_of_date']
    data = result['data']

    lines.append(f'Quarter:    {q}')
    lines.append(f'As-of date: {aod}')
    lines.append(f'Keys found: {len(data)} / {len(ORDERED_KEYS)}')
    lines.append('')
    lines.append(f'{"KEY":<25} {"LEVEL":>12} {"ACTUAL%":>9} {"INTERIM%":>9}')
    lines.append('-' * 60)

    missing = []
    for key in ORDERED_KEYS:
        v = data.get(key)
        if v:
            level  = f'{v["level"]:,.0f}' if v['level'] is not None else '      --'
            actual = f'{v["actual_alloc"]:.1f}' if v['actual_alloc'] is not None else '  --'
            intr   = f'{v["interim_target"]:.1f}' if v['interim_target'] is not None else '  --'
            lines.append(f'{key:<25} {level:>12} {actual:>9} {intr:>9}')
        else:
            lines.append(f'{key:<25} {"MISSING":>12}')
            missing.append(key)

    # Spot-check
    expected = SPOT_CHECK.get(q)
    spot_ok = True
    if expected:
        lines.append('')
        lines.append('--- Spot-check vs. known values ---')
        for key, metrics in expected.items():
            v = data.get(key, {})
            for metric, exp_val in metrics.items():
                got = v.get(metric)
                ok  = got is not None and abs(got - exp_val) < 0.15
                tag = 'OK' if ok else f'MISMATCH (expected {exp_val}, got {got})'
                if not ok:
                    spot_ok = False
                lines.append(f'  {key}.{metric}: {tag}')

    _save(os.path.join(OUT_DIR, f'{pdf_name}.txt'), lines)

    status = 'OK' if not missing and spot_ok else ('SPOT_FAIL' if not spot_ok else f'MISSING:{",".join(missing[:3])}')
    return q, status


def _save(path, lines):
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(str(l) for l in lines))


def main():
    if len(sys.argv) > 1:
        pdfs = list(sys.argv[1:])
    else:
        pdfs = sorted(
            os.path.join(SAMPLE_DIR, f)
            for f in os.listdir(SAMPLE_DIR)
            if f.lower().endswith('.pdf')
        )

    if not pdfs:
        print(f'No PDFs found in {SAMPLE_DIR}')
        sys.exit(1)

    print(f'\nTesting {len(pdfs)} PDFs  (results -> {OUT_DIR})\n')
    print(f'{"PDF":<45} {"QUARTER":<12} {"STATUS"}')
    print('-' * 72)

    errors = 0
    no_tables = 0
    for pdf_path in pdfs:
        name = os.path.basename(pdf_path)[:44]
        quarter, status = process(pdf_path)
        q_str = quarter if quarter and quarter != 'NO_TABLE' else '---'
        print(f'{name:<45} {q_str:<12} {status}')
        if status == 'NO_TABLE':
            no_tables += 1
        elif status != 'OK':
            errors += 1

    print()
    ok = len(pdfs) - errors - no_tables
    print(f'Done.  OK={ok}  NO_TABLE={no_tables} (expected)  FAILED={errors}')
    print(f'Detailed results in: {OUT_DIR}')


if __name__ == '__main__':
    main()
