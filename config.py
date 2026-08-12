"""
config.py — All constants for the USAF_TXTRS pipeline.

Column order, row aliases, and meta fields are ABSOLUTE — do not change
without also updating the master CSV headers.
"""

import os

# ── Paths ─────────────────────────────────────────────────────────────────────
BASE_DIR     = os.path.dirname(os.path.abspath(__file__))
DOWNLOAD_DIR = os.path.join(BASE_DIR, 'downloads')
OUTPUT_DIR   = os.path.join(BASE_DIR, 'output')
MASTER_DIR   = os.path.join(BASE_DIR, 'Master_Data')
MASTER_FILE  = os.path.join(MASTER_DIR, 'Master_USAF_TXTRS_DATA.csv')

# ── Source ────────────────────────────────────────────────────────────────────
BASE_URL = 'https://trs.texas.gov/about/trustees/board-meeting-materials'

# ── Browser ───────────────────────────────────────────────────────────────────
HEADLESS_MODE = True
WAIT_TIMEOUT  = 60

# ── Job identity ──────────────────────────────────────────────────────────────
JOB_NAME = 'USAF_TXTRS'

# ── Date targeting ───────────────────────────────────────────────────────────
# None  = always pick the latest meeting dynamically
# 'YYYY' = restrict to that year (e.g. '2025')
# 'YYYY-QN' = restrict to that specific quarter (e.g. '2025-Q2')
TARGET_DATE = None

# ── PDF selection keywords (priority order) ──────────────────────────────────
# The scraper scans each board-book title and scores against these.
# Higher-priority keywords should come first.
IMC_KEYWORDS = [
    'investment committee',   # highest priority (modern naming)
    'imc',
    'imd',                    # "Investment Management Division" (older naming)
    'investment management',
]

# ── Table search keywords ─────────────────────────────────────────────────────
# Page must match at least TABLE_CONFIRM_MIN of these to be the target page.
TABLE_KEYWORDS = [
    'asset allocation compliance',
    'asset allocation detail',
    'investment exposure',
    'total fund',
    'global equity',
]
TABLE_CONFIRM_MIN = 3

# ── Row label aliases ─────────────────────────────────────────────────────────
# Maps normalised (lowercase, collapsed-whitespace) PDF text → canonical key.
# 'RISKPARITY' appears twice; the scraper promotes the second occurrence to
# 'RISKPARITYSTRATEGIES' automatically.
ROW_ALIASES = {
    'investment exposure':                           'TOTALEXPOSURE',
    'global equity':                                 'EQUITIES',
    'all country':                                   'DOMESTICEQUITIES',
    'total all country':                             'DOMESTICEQUITIES',
    'total u.s.a.':                                 'DOMESTICEQUITIES',   # 2024 AON format
    'usa':                                           '_SKIP',
    'non-u.s. developed':                            'DEVELOPEDEQUITIES',
    'non-us developed':                              'DEVELOPEDEQUITIES',
    'emerging markets':                              'EMEQUITIES',
    'private equity':                                'PRIVATEEQUITY',
    'stable value':                                  'STABLEVALUE',
    'government bonds - nominal':                    'GOVERNMENTBONDS',
    'government bonds nominal':                      'GOVERNMENTBONDS',
    'government bonds – nominal':                    'GOVERNMENTBONDS',
    'government bonds':                              'GOVERNMENTBONDS',   # 2024 AON (no suffix)
    'government bonds - real':                       '_SKIP',
    'government bonds – real':                       '_SKIP',
    'government bonds real':                         '_SKIP',
    'stable value hedge funds':                      'HEDGEFUNDS',
    'hedge funds':                                   'HEDGEFUNDS',
    'absolute return':                               'ABSOLUTERETURN',
    'real return':                                   'REALRETURN',
    'real estate':                                   'REALESTATE',
    'enri':                                          'NATURALRESOURCES',
    'energy, natural resource and inf.':             'NATURALRESOURCES',
    'energy, natural resources and infrastructure':  'NATURALRESOURCES',
    'energy, natural resource & infrastructure':     'NATURALRESOURCES',
    'commodities':                                   'COMMODITIES',
    'risk parity':                                   'RISKPARITY',   # 1st → RISKPARITY, 2nd → RISKPARITYSTRATEGIES
    'net asset allocation':                          'NETASSETALLOCATION',
    'cash equivalents':                              'CASH',
    'cash':                                          'CASH',
    'asset allocation leverage':                     'LEVERAGE',
    'total fund':                                    'TOTAL',
}

# ── Absolute output row order ─────────────────────────────────────────────────
# This order is fixed and matches the master CSV column layout.
ORDERED_KEYS = [
    'TOTALEXPOSURE',
    'DOMESTICEQUITIES',
    'DEVELOPEDEQUITIES',
    'EMEQUITIES',
    'PRIVATEEQUITY',
    'EQUITIES',
    'GOVERNMENTBONDS',
    'HEDGEFUNDS',
    'ABSOLUTERETURN',
    'STABLEVALUE',
    'REALESTATE',
    'NATURALRESOURCES',
    'COMMODITIES',
    'REALRETURN',
    'RISKPARITY',
    'RISKPARITYSTRATEGIES',
    'CASH',
    'LEVERAGE',
    'NETASSETALLOCATION',
    'TOTAL',
]

# ── Human-readable key names (absolute — matches the sample XLSX bible) ───────
KEY_DESCRIPTIONS = {
    'TOTALEXPOSURE':        'Total Exposure',
    'DOMESTICEQUITIES':     'Domestic Equities',
    'DEVELOPEDEQUITIES':    'Developed Equities',
    'EMEQUITIES':           'EM Equities',
    'PRIVATEEQUITY':        'Private Equity',
    'EQUITIES':             'Equities',
    'GOVERNMENTBONDS':      'Government Bonds',
    'HEDGEFUNDS':           'Hedge Funds',
    'ABSOLUTERETURN':       'Absolute Return',
    'STABLEVALUE':          'Stable Value',
    'REALESTATE':           'Real Estate',
    'NATURALRESOURCES':     'Natural Resources',
    'COMMODITIES':          'Commodities',
    'REALRETURN':           'Real Return',
    'RISKPARITY':           'Risk Parity',
    'RISKPARITYSTRATEGIES': 'Risk Parity Strategies',
    'CASH':                 'Cash',
    'LEVERAGE':             'Leverage',
    'NETASSETALLOCATION':   'Net Asset Allocation',
    'TOTAL':                'Total',
}

# ── Column definitions (absolute, matches master CSV header row 0) ────────────
# Tuple: (column_id, human_description, row_key, metric)
# metric: 'LEVEL' | 'ACTUALALLOCATION' | 'TARGETALLOCATION'
#
# Arrangement: METRIC-GROUPED (matches sample bible arrangement):
#   cols 1-20  → all keys for LEVEL
#   cols 21-40 → all keys for ACTUALALLOCATION
#   cols 41-60 → all keys for TARGETALLOCATION
#
# SPECIFIED suffix applies to: EQUITIES, COMMODITIES, REALRETURN
COLUMNS = []
for _metric, _metric_label in [
    ('LEVEL',            'Level'),
    ('ACTUALALLOCATION', 'Actual Allocation'),
    ('TARGETALLOCATION', 'Target Allocation'),
]:
    for _key in ORDERED_KEYS:
        _suffix = 'SPECIFIED' if _key in ('EQUITIES', 'COMMODITIES', 'REALRETURN') else 'NONE'
        _code   = f'TXTRS.{_key}.{_metric}.{_suffix}.Q.1@TXTRS'
        _name   = KEY_DESCRIPTIONS.get(_key, _key)
        _desc   = f'TXTRS, {_name}, {_metric_label}, {_suffix.title()}'
        COLUMNS.append((_code, _desc, _key, _metric))

# Build fast lookup maps
CODE_ROW   = {col[0]: col[2] for col in COLUMNS}  # code → row_key
CODE_METRIC = {col[0]: col[3] for col in COLUMNS}  # code → metric

# ── Master CSV header rows (absolute, immutable) ──────────────────────────────
# Row 0 (index 0 in file): codes
# Row 1 (index 1 in file): descriptions
# These exactly replicate the master CSV headers.
MASTER_CODE_HEADER  = [''] + [col[0] for col in COLUMNS]
MASTER_DESC_HEADER  = [''] + [col[1] for col in COLUMNS]

# Exact code list (for ordering output columns)
COLUMN_CODES = [col[0] for col in COLUMNS]

# ── NA handling ───────────────────────────────────────────────────────────────
NA_OUTPUT_VALUE = 'NA'

# ── META file columns ─────────────────────────────────────────────────────────
META_COLUMNS = [
    'CODE', 'CODE_MNEMONIC', 'DESCRIPTION', 'FREQUENCY', 'MULTIPLIER',
    'AGGREGATION_TYPE', 'UNIT_TYPE', 'DATA_TYPE', 'DATA_UNIT',
    'SEASONALLY_ADJUSTED', 'ANNUALIZED', 'PROVIDER_MEASURE_URL',
    'PROVIDER', 'SOURCE', 'SOURCE_DESCRIPTION', 'COUNTRY', 'DATASET',
]

META_STATIC = {
    'FREQUENCY':          'Q',
    'MULTIPLIER':         0,
    'AGGREGATION_TYPE':   'UNDEFINED',
    'UNIT_TYPE':          'LEVEL',
    'DATA_TYPE':          'PERCENT',
    'DATA_UNIT':          'PERCENT',
    'SEASONALLY_ADJUSTED': 'NSA',
    'ANNUALIZED':         False,
    'PROVIDER_MEASURE_URL': 'https://trs.texas.gov/about/trustees/board-meeting-materials',
    'PROVIDER':           'AfricaAI',
    'SOURCE':             'TXTRS',
    'SOURCE_DESCRIPTION': 'Teacher Retirement System of Texas',
    'COUNTRY':            'USA',
    'DATASET':            'TXTRS',
}

# ── Quarter helper ────────────────────────────────────────────────────────────
# Maps calendar month-end dates to fiscal quarters.
# TRS reports quarterly "as of" dates.
MONTH_TO_QUARTER = {
    3: 'Q1',   # as of March 31   → Q1
    6: 'Q2',   # as of June 30    → Q2
    9: 'Q3',   # as of Sept 30    → Q3
    12: 'Q4',  # as of Dec 31     → Q4
}
