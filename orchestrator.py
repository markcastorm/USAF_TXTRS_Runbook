"""
orchestrator.py — Pipeline coordinator for USAF_TXTRS.

Normal mode (default):
  1. Check master CSV for the last available quarter
  2. scraper.download()             → downloads latest IMC/IMD board book PDF
  3. extractor.extract()            → parses Asset Allocation table
  4. file_generator.generate_files()→ updates master, writes outputs

Backfill mode (--backfill):
  1. Read all quarters already in master
  2. scraper.download_backfill()    → downloads PDFs for every meeting NOT
                                      already fully covered in master
  3. For each PDF: extract → skip if quarter already present → append new rows
  4. file_generator.generate_output_files() → one output set from full master

Returns 0 on success, 1 on failure.
"""

import logging
import os

import scraper
import extractor
from extractor import NoTableFoundError
import file_generator

logger = logging.getLogger(__name__)


def _quarter_gap(from_q, to_q):
    """
    Return how many quarters `to_q` is ahead of `from_q`.
    e.g. ('2024-Q4', '2026-Q1') → 5
    """
    def to_idx(q):
        year, qn = q.split('-')
        return int(year) * 4 + int(qn[1])
    return to_idx(to_q) - to_idx(from_q)


def main():
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
    )

    logger.info('=' * 60)
    logger.info('USAF_TXTRS Pipeline — Starting')
    logger.info('=' * 60)

    # Step 0: Current master state
    last_q = file_generator.last_master_quarter()
    logger.info(f'Last master quarter: {last_q or "none (empty master)"}')

    # Step 1: Download latest IMC/IMD PDF
    logger.info('--- Step 1: Downloading latest PDF ---')
    try:
        dl = scraper.download()
    except Exception as exc:
        logger.error(f'Scraper failed: {exc}', exc_info=True)
        return 1

    pdf_path    = dl['pdf_path']
    meeting_url = dl['meeting_url']
    logger.info(f'PDF downloaded: {pdf_path}')
    logger.info(f'Meeting page:   {meeting_url}')

    # Step 2: Extract table from latest PDF
    logger.info('--- Step 2: Extracting table ---')
    try:
        result = extractor.extract(pdf_path)
    except NoTableFoundError as exc:
        logger.warning(f'DATA_NOT_AVAILABLE: {exc}')
        logger.warning('This PDF does not contain an Asset Allocation table — '
                       'general board book or no investment data this period. '
                       'No master update performed.')
        return 0
    except Exception as exc:
        logger.error(f'Extraction failed: {exc}', exc_info=True)
        return 1

    quarter = result['quarter']
    as_of   = result['as_of_date']
    n_keys  = len(result['data'])
    logger.info(f'Quarter: {quarter}  As-of: {as_of}  Keys extracted: {n_keys}')

    # Step 3: Gap detection — auto-trigger backfill if quarters are missing
    if last_q is not None:
        gap = _quarter_gap(last_q, quarter)
        if gap > 1:
            logger.info(
                f'Gap detected: master ends at {last_q}, latest data is {quarter} '
                f'({gap - 1} quarter(s) missing) — switching to backfill mode'
            )
            return run_backfill()
        if gap <= 0:
            logger.info(f'Quarter {quarter} already in master — regenerating outputs only')

    # Step 4: Normal single-quarter append + output generation
    logger.info('--- Step 3: Generating outputs ---')
    try:
        output_dir = file_generator.generate_files(result)
    except Exception as exc:
        logger.error(f'File generation failed: {exc}', exc_info=True)
        return 1

    logger.info('=' * 60)
    logger.info(f'USAF_TXTRS Pipeline — Complete')
    logger.info(f'Quarter: {quarter} | Output: {output_dir}')
    logger.info('=' * 60)
    return 0


def run_backfill():
    """
    Backfill mode: scan ALL past meetings on the archive, download PDFs for
    any quarter not already in master, append them in chronological order,
    and produce a single set of output files at the end.
    """
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
    )

    logger.info('=' * 60)
    logger.info('USAF_TXTRS Pipeline — Backfill Mode')
    logger.info('=' * 60)

    # Step 0: Inventory — what quarters do we already have?
    existing = set(file_generator.all_master_quarters())
    logger.info(f'Quarters already in master ({len(existing)}): '
                f'{sorted(existing)[0] if existing else "none"} … '
                f'{sorted(existing)[-1] if existing else "none"}')

    # Step 1: Scrape — download PDFs for meetings not covered by existing quarters
    logger.info('--- Step 1: Scraping archive for gap meetings ---')
    try:
        downloads = scraper.download_backfill(existing)
    except Exception as exc:
        logger.error(f'Backfill scraper failed: {exc}', exc_info=True)
        return 1

    if not downloads:
        logger.info('No new PDFs found — master is already up to date')
        return 0

    logger.info(f'PDFs collected: {len(downloads)}')

    # Step 2: Extract each PDF, append new quarters to master
    logger.info(f'--- Step 2: Extracting {len(downloads)} PDFs ---')
    added   = []
    skipped = []
    failed  = []

    for dl in downloads:
        pdf_path = dl['pdf_path']
        name     = os.path.basename(pdf_path)
        logger.info(f'Extracting: {name}')

        try:
            result = extractor.extract(pdf_path)
        except NoTableFoundError as exc:
            logger.warning(f'  No investment table in {name}: {exc}')
            skipped.append(name)
            continue
        except Exception as exc:
            logger.error(f'  Extraction failed for {name}: {exc}', exc_info=True)
            failed.append(name)
            continue

        quarter = result['quarter']
        as_of   = result.get('as_of_date', '')
        n_keys  = len(result['data'])
        logger.info(f'  Quarter: {quarter}  As-of: {as_of}  Keys: {n_keys}')

        if quarter in existing:
            logger.info(f'  Quarter {quarter} already in master — skipping')
            skipped.append(name)
            continue

        q_written, is_new = file_generator.update_master(result)
        if is_new:
            existing.add(q_written)
            added.append(q_written)
            logger.info(f'  Appended {q_written} to master')

    logger.info(f'Summary — added: {sorted(added)}, '
                f'skipped: {len(skipped)}, failed: {len(failed)}')

    if not added:
        logger.info('No new quarters were appended — no output files generated')
        return 0

    # Step 3: Generate one set of output files from the full updated master
    logger.info('--- Step 3: Generating output files ---')
    try:
        output_dir = file_generator.generate_output_files()
    except Exception as exc:
        logger.error(f'File generation failed: {exc}', exc_info=True)
        return 1

    logger.info('=' * 60)
    logger.info(f'Backfill complete.')
    logger.info(f'New quarters added: {sorted(added)}')
    logger.info(f'Output: {output_dir}')
    logger.info('=' * 60)
    return 0
