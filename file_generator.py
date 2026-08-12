"""
file_generator.py — Write USAF_TXTRS output files and update master CSV.

Outputs per run:
  output/<timestamp>/
    USAF_TXTRS_DATA_<YYYYMMDD>.xlsx   ← DATA file (2-header-row format)
    USAF_TXTRS_META_<YYYYMMDD>.xlsx   ← META file (one row per column)
    USAF_TXTRS_<timestamp>.zip
  output/latest/                      ← always mirrors the latest run

Master CSV (Master_Data/Master_USAF_TXTRS_DATA.csv):
  - Loaded at startup
  - New quarters appended (existing rows never overwritten)
  - Saved back after update

Public API:
    generate_files(extraction_result, pdf_date_str) → output_dir
"""

import os
import csv
import shutil
import zipfile
import logging
from datetime import datetime

import openpyxl
import pandas as pd

import config

logger = logging.getLogger(__name__)

NA = config.NA_OUTPUT_VALUE   # 'NA'


# ── Master CSV helpers ────────────────────────────────────────────────────────

def _load_master():
    """
    Load Master CSV into a dict {quarter_str: {col_code: value}}.
    Skips the two header rows.
    """
    if not os.path.exists(config.MASTER_FILE):
        logger.warning(f'Master file not found: {config.MASTER_FILE}')
        return {}

    master = {}
    with open(config.MASTER_FILE, newline='', encoding='utf-8') as fh:
        reader = csv.reader(fh)
        rows = list(reader)

    # rows[0] = code header, rows[1] = description header, rows[2:] = data
    if len(rows) < 3:
        return {}

    code_row = rows[0]   # ['', 'TXTRS.TOTALEXPOSURE.LEVEL...', ...]
    for row in rows[2:]:
        if not row or not row[0]:
            continue
        quarter = row[0]
        rec = {}
        for i, code in enumerate(code_row[1:], start=1):
            rec[code] = row[i] if i < len(row) else ''
        master[quarter] = rec

    logger.info(f'Loaded master: {len(master)} quarters ({sorted(master.keys())[0]} … {sorted(master.keys())[-1]})')
    return master


def _build_new_row(extraction_result):
    """
    Build a {col_code: value} dict from an extraction result.
    LEVEL values (balances in $M) are formatted with thousands separators
    for uniformity with the master CSV (e.g. 84886 → "84,886").
    Percentage values (ACTUALALLOCATION, TARGETALLOCATION) are stored as-is.
    """
    quarter = extraction_result['quarter']
    data    = extraction_result['data']   # {KEY: {level, actual_alloc, interim_target}}

    row = {}
    for col_code, _desc, row_key, metric in config.COLUMNS:
        rec = data.get(row_key, {})
        if metric == 'LEVEL':
            v = rec.get('level')
        elif metric == 'ACTUALALLOCATION':
            v = rec.get('actual_alloc')
        else:   # TARGETALLOCATION
            v = rec.get('interim_target')

        if v is None:
            row[col_code] = NA
        elif isinstance(v, str):
            row[col_code] = v
        elif metric == 'LEVEL':
            # Format balance values with thousands separators: 84886 → "84,886"
            row[col_code] = f'{int(v):,}' if v == int(v) else f'{v:,.2f}'
        else:
            # Percentages: preserve as-is
            row[col_code] = str(int(v)) if v == int(v) else str(v)
    return quarter, row


def _save_master(master):
    """Write master dict back to CSV (two header rows + data rows, chronological)."""
    os.makedirs(config.MASTER_DIR, exist_ok=True)
    with open(config.MASTER_FILE, 'w', newline='', encoding='utf-8') as fh:
        writer = csv.writer(fh)
        writer.writerow(config.MASTER_CODE_HEADER)
        writer.writerow(config.MASTER_DESC_HEADER)
        for quarter in sorted(master.keys()):
            rec = master[quarter]
            row = [quarter] + [rec.get(code, NA) for code in config.COLUMN_CODES]
            writer.writerow(row)

    logger.info(f'Master saved: {config.MASTER_FILE} ({len(master)} quarters)')


def update_master(extraction_result):
    """
    Append a new quarter to the master CSV if it doesn't already exist.
    Returns (quarter_str, is_new).
    """
    master = _load_master()
    quarter, new_row = _build_new_row(extraction_result)

    if quarter in master:
        logger.info(f'Quarter {quarter} already in master — no update')
        return quarter, False

    master[quarter] = new_row
    _save_master(master)
    logger.info(f'Appended {quarter} to master CSV')
    return quarter, True


def last_master_quarter():
    """Return the most recent quarter in the master CSV, or None."""
    master = _load_master()
    if not master:
        return None
    return sorted(master.keys())[-1]


def all_master_quarters():
    """Return sorted list of all quarter strings currently in the master CSV."""
    return sorted(_load_master().keys())


def generate_output_files():
    """
    Generate timestamped DATA xlsx, META xlsx, and ZIP from the current master
    state — without needing a specific extraction result.  Used after backfill
    when multiple quarters have been appended in one session.

    Returns:
        output_dir: path to the timestamped run directory
    """
    date_str   = datetime.now().strftime('%Y%m%d')
    timestamp  = datetime.now().strftime('%Y%m%d_%H%M%S')
    run_dir    = os.path.join(config.OUTPUT_DIR, timestamp)
    latest_dir = os.path.join(config.OUTPUT_DIR, 'latest')

    os.makedirs(run_dir, exist_ok=True)
    os.makedirs(latest_dir, exist_ok=True)

    data_path = _write_data(None, date_str, run_dir)
    meta_path = _write_meta(date_str, run_dir)
    zip_path  = _write_zip(timestamp, run_dir, [data_path, meta_path])

    if os.path.exists(latest_dir):
        shutil.rmtree(latest_dir)
    shutil.copytree(run_dir, latest_dir)
    logger.info(f'Copied output to {latest_dir}')

    return run_dir


# ── DATA xlsx ─────────────────────────────────────────────────────────────────

def _write_data(extraction_result, date_str, run_dir):
    """Write USAF_TXTRS_DATA_<date>.xlsx with two header rows + data."""
    filename = f'USAF_TXTRS_DATA_{date_str}.xlsx'
    path     = os.path.join(run_dir, filename)

    master = _load_master()
    # Use the full master (all quarters), sorted
    quarters = sorted(master.keys())

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Data'

    # Row 1: codes (blank first cell)
    ws.append([''] + config.COLUMN_CODES)
    # Row 2: descriptions
    ws.append([''] + [col[1] for col in config.COLUMNS])

    # Data rows
    for q in quarters:
        rec  = master[q]
        row  = [q] + [rec.get(code, NA) for code in config.COLUMN_CODES]
        ws.append(row)

    wb.save(path)
    logger.info(f'DATA xlsx: {path} ({len(quarters)} quarters)')
    return path


# ── META xlsx ─────────────────────────────────────────────────────────────────

def _write_meta(date_str, run_dir):
    """Write USAF_TXTRS_META_<date>.xlsx — one row per output column."""
    filename = f'USAF_TXTRS_META_{date_str}.xlsx'
    path     = os.path.join(run_dir, filename)

    rows = []
    for col_code, col_desc, row_key, metric in config.COLUMNS:
        row = dict(config.META_STATIC)
        row['CODE']          = col_code
        row['CODE_MNEMONIC'] = col_code.rsplit('.', 1)[0]   # drop trailing frequency
        row['DESCRIPTION']   = col_desc
        # Override UNIT_TYPE for LEVEL columns
        if metric == 'LEVEL':
            row['UNIT_TYPE'] = 'LEVEL'
            row['DATA_TYPE'] = 'LEVEL'
            row['DATA_UNIT'] = 'USD_M'
        else:
            row['UNIT_TYPE'] = 'PERCENT'
            row['DATA_TYPE'] = 'PERCENT'
            row['DATA_UNIT'] = 'PERCENT'
        rows.append(row)

    pd.DataFrame(rows, columns=config.META_COLUMNS).to_excel(
        path, index=False, engine='openpyxl'
    )
    logger.info(f'META xlsx: {path} ({len(rows)} columns)')
    return path


# ── ZIP ───────────────────────────────────────────────────────────────────────

def _write_zip(timestamp, run_dir, files):
    path = os.path.join(run_dir, f'USAF_TXTRS_{timestamp}.zip')
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(f, os.path.basename(f))
    logger.info(f'ZIP: {path}')
    return path


# ── Public entry point ────────────────────────────────────────────────────────

def generate_files(extraction_result):
    """
    Update master CSV and generate timestamped output files.

    Args:
        extraction_result: dict from extractor.extract()

    Returns:
        output_dir: path to the timestamped run directory
    """
    quarter = extraction_result['quarter']
    # Use YYYYMMDD from the as_of_date for file naming
    as_of_raw = extraction_result.get('as_of_date', '')
    try:
        # Parse the date for a compact filename stamp
        # Handles "March 31, 2026" and "3/31/2026"
        if '/' in as_of_raw:
            parts = as_of_raw.split('/')
            date_str = f"{parts[2]}{int(parts[0]):02d}{int(parts[1]):02d}"
        else:
            dt = datetime.strptime(as_of_raw, '%B %d, %Y')
            date_str = dt.strftime('%Y%m%d')
    except Exception:
        date_str = quarter.replace('-', '')

    timestamp  = datetime.now().strftime('%Y%m%d_%H%M%S')
    run_dir    = os.path.join(config.OUTPUT_DIR, timestamp)
    latest_dir = os.path.join(config.OUTPUT_DIR, 'latest')

    os.makedirs(run_dir, exist_ok=True)
    os.makedirs(latest_dir, exist_ok=True)

    # Update master CSV first (so DATA file includes the new row)
    quarter_written, is_new = update_master(extraction_result)
    if not is_new:
        logger.info(f'Quarter {quarter_written} already existed — DATA file will reflect current master')

    data_path = _write_data(extraction_result, date_str, run_dir)
    meta_path = _write_meta(date_str, run_dir)
    zip_path  = _write_zip(timestamp, run_dir, [data_path, meta_path])

    # Refresh latest/
    if os.path.exists(latest_dir):
        shutil.rmtree(latest_dir)
    shutil.copytree(run_dir, latest_dir)
    logger.info(f'Copied output to {latest_dir}')

    return run_dir
