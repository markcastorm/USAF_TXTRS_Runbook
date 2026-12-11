"""
scraper.py — Download the TRS Investment Committee (IMC/IMD) board book PDF.

Uses Playwright (Chromium + playwright-stealth) for reliable rendering of
the JavaScript-heavy TRS board meeting pages.  Selenium/undetected-chromedriver
was replaced because the meeting-detail pages return empty content in headless
Chrome but render correctly under Playwright.

Flow:
  1. Navigate to BASE_URL (board meeting materials archive)
  2. Find the most recent meeting with a "Board Books" link
     (or a specific year/quarter when config.TARGET_DATE is set)
  3. Click the Board Books link from the archive listing (human-like)
  4. Wait for the meeting detail page to fully render (networkidle + selector)
  5. Score each board-book link against IMC_KEYWORDS; pick the best match
  6. Download the PDF via requests (using the live browser session cookies)

Returns:
    {
        'pdf_path':    absolute path to downloaded PDF,
        'meeting_url': URL of the meeting detail page,
        'as_of_hint':  date string scraped from meeting title,
    }
"""

import os
import time
import random
import logging
import requests
import urllib3
from datetime import datetime

import config

logger = logging.getLogger(__name__)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

_BASE_DOMAIN = 'https://trs.texas.gov'

_HEADERS = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/124.0.0.0 Safari/537.36'
    ),
    'Accept-Language': 'en-US,en;q=0.9',
}


# ── Helpers ───────────────────────────────────────────────────────────────────

def _human_delay(lo=0.8, hi=2.2):
    time.sleep(random.uniform(lo, hi))


def _build_page():
    """
    Launch a Playwright Chromium page with stealth patches applied.
    Returns (playwright, browser, context, page).
    Caller MUST call close() on each object in reverse order.
    """
    from playwright.sync_api import sync_playwright

    pw = sync_playwright().start()

    browser = pw.chromium.launch(
        headless=config.HEADLESS_MODE,
        args=[
            '--no-sandbox',
            '--disable-dev-shm-usage',
            '--disable-gpu',
            '--window-size=1920,1080',
            '--lang=en-US,en;q=0.9',
        ],
    )

    context = browser.new_context(
        viewport={'width': 1920, 'height': 1080},
        locale='en-US',
        timezone_id='America/Chicago',
        accept_downloads=True,
        extra_http_headers={'Accept-Language': 'en-US,en;q=0.9'},
    )

    page = context.new_page()

    try:
        from playwright_stealth import Stealth
        Stealth().apply_stealth_sync(page)
        logger.info('Stealth patches applied')
    except Exception:
        logger.warning('playwright-stealth unavailable; proceeding without stealth')

    return pw, browser, context, page


def _score_imc_link(title):
    """Score a board-book link title against IMC_KEYWORDS. Higher = better."""
    t = title.lower()
    for i, kw in enumerate(config.IMC_KEYWORDS):
        if kw in t:
            return len(config.IMC_KEYWORDS) - i
    return 0


def _meeting_matches_filter(href, title, target_year, target_quarter):
    """Return True if this meeting href/title matches the configured filter."""
    combined = (href + ' ' + title).lower()
    if target_year and str(target_year) not in combined:
        return False
    if target_quarter:
        q_months = {
            'q1': ['january', 'february', 'march'],
            'q2': ['april', 'may', 'june'],
            'q3': ['july', 'august', 'september'],
            'q4': ['october', 'november', 'december'],
        }
        months = q_months.get(target_quarter.lower(), [])
        if months and not any(m in combined for m in months):
            return False
    return True


def _is_valid_pdf(path):
    """Return True if file starts with the PDF magic bytes %PDF."""
    try:
        with open(path, 'rb') as fh:
            return fh.read(4) == b'%PDF'
    except Exception:
        return False


def _download_via_requests(url, dest_path, cookies=None):
    """Download url → dest_path via requests. Returns True on success."""
    try:
        resp = requests.get(
            url,
            headers=_HEADERS,
            cookies=cookies or {},
            stream=True,
            timeout=120,
            verify=False,
        )
        resp.raise_for_status()
        ct = resp.headers.get('Content-Type', '')
        if 'html' in ct and 'pdf' not in ct:
            logger.warning(f'Response is HTML, not PDF (Content-Type: {ct})')
            return False
        with open(dest_path, 'wb') as fh:
            for chunk in resp.iter_content(65536):
                if chunk:
                    fh.write(chunk)
        size = os.path.getsize(dest_path)
        if size < 50_000:
            logger.warning(f'Downloaded file is suspiciously small: {size} bytes')
            return False
        if not _is_valid_pdf(dest_path):
            logger.warning(f'Downloaded content is not a valid PDF (no %PDF header)')
            os.remove(dest_path)
            return False
        logger.info(f'Downloaded {size:,} bytes → {dest_path}')
        return True
    except Exception as exc:
        logger.warning(f'requests download failed: {exc}')
        return False


def _try_download_pdf(context, page, original_href, full_url, filename, dest_path, meeting_url):
    """
    Download a PDF using up to four methods, falling through on each failure.

    TRS board-book links use target="_blank" — Chrome opens them in its inline
    PDF viewer (not a download dialog), so page.expect_download() never fires
    for a raw link.click().  Four methods are tried in order:

    1. JS-forced download: inject <a download> → click it.
       The `download` attribute on a same-origin <a> bypasses the inline viewer
       and forces a real browser download, which page.expect_download() captures.

    2. context.expect_page(): let the real link open a new tab, capture its URL,
       close the tab, then fetch the PDF URL with context.request.get() + Referer.

    3. context.request.get() with Referer header: direct Playwright fetch.
       Passing Referer satisfies CDN checks that rejected bare API requests.

    4. requests with browser cookies: last-resort plain HTTP download.

    Returns True on success, False if all methods fail.
    """
    # ── Method 1: JS-forced download via injected <a download> ────────────────
    # Same-origin PDFs: the `download` attribute overrides target="_blank" and
    # Chrome's inline PDF viewer, triggering a real download event.
    try:
        safe_href = original_href.replace("'", "\\'")
        safe_name = filename.replace("'", "\\'")
        with page.expect_download(timeout=120_000) as dl_info:
            page.evaluate(f"""
                (() => {{
                    const a = document.createElement('a');
                    a.href = '{safe_href}';
                    a.download = '{safe_name}';
                    a.style.display = 'none';
                    document.body.appendChild(a);
                    a.click();
                    document.body.removeChild(a);
                }})()
            """)
        dl_obj = dl_info.value
        dl_obj.save_as(dest_path)
        size = os.path.getsize(dest_path)
        if size >= 50_000 and _is_valid_pdf(dest_path):
            logger.info(f'Downloaded {size:,} bytes → {dest_path} (js-download)')
            return True
        reason = f'too small ({size} B)' if size < 50_000 else 'not a valid PDF'
        logger.warning(f'JS download {reason}; trying new-tab approach')
        if os.path.exists(dest_path):
            os.remove(dest_path)
    except Exception as exc:
        logger.warning(f'JS download failed ({exc}); trying new-tab approach')

    # ── Method 2: Click link → capture new tab → fetch URL with Referer ───────
    # For servers that do Referer/origin checks, using the actual browser-opened
    # tab URL is more reliable than constructing the URL manually.
    try:
        link_el = page.locator(f'a[href="{original_href}"]').first
        link_el.scroll_into_view_if_needed(timeout=15_000)
        link_el.wait_for(state='visible', timeout=15_000)
        with context.expect_page(timeout=30_000) as new_page_info:
            link_el.click(timeout=15_000)
        new_tab = new_page_info.value
        try:
            new_tab.wait_for_load_state('domcontentloaded', timeout=30_000)
        except Exception:
            pass
        pdf_url = new_tab.url
        logger.info(f'New tab opened: {pdf_url}')
        new_tab.close()

        resp = context.request.get(
            pdf_url,
            headers={'Referer': meeting_url, 'Accept': 'application/pdf,*/*'},
            timeout=120_000,
        )
        if resp.ok:
            body = resp.body()
            if len(body) >= 50_000 and body[:4] == b'%PDF':
                with open(dest_path, 'wb') as fh:
                    fh.write(body)
                logger.info(f'Downloaded {len(body):,} bytes → {dest_path} (new-tab+api)')
                return True
            reason = f'too small ({len(body)} B)' if len(body) < 50_000 else 'not a valid PDF'
            logger.warning(f'New-tab API response {reason}')
    except Exception as exc:
        logger.warning(f'New-tab approach failed ({exc}); trying API fallback')

    # ── Method 3: context.request.get() with Referer header ───────────────────
    # Passing a Referer satisfies CDN checks that blocked bare API requests.
    try:
        resp = context.request.get(
            full_url,
            headers={'Referer': meeting_url, 'Accept': 'application/pdf,*/*'},
            timeout=120_000,
        )
        if resp.ok:
            body = resp.body()
            if len(body) >= 50_000 and body[:4] == b'%PDF':
                with open(dest_path, 'wb') as fh:
                    fh.write(body)
                logger.info(f'Downloaded {len(body):,} bytes → {dest_path} (api+referer)')
                return True
            reason = f'too small ({len(body)} B)' if len(body) < 50_000 else 'not a valid PDF'
            logger.warning(f'API+Referer response {reason}')
    except Exception as exc:
        logger.warning(f'API+Referer download failed ({exc}); trying requests fallback')

    # ── Method 4: requests with browser cookies ────────────────────────────────
    cookies = {c['name']: c['value'] for c in context.cookies()}
    return _download_via_requests(full_url, dest_path, cookies)


# ── Backfill helpers ──────────────────────────────────────────────────────────

def _year_can_be_skipped(year, existing_quarters):
    """
    Return True if every meeting from `year` can only produce quarters we already have.

    The latest data a meeting in year Y can report is roughly Q2 of Y (a July
    meeting reports June 30 data).  If we already have Q3 and Q4 of Y, we must
    also have Q1 and Q2, so no year-Y meeting can produce anything new.
    """
    return (
        f'{year}-Q3' in existing_quarters and
        f'{year}-Q4' in existing_quarters
    )


def _collect_pdf_from_meeting_page(context, page, info, run_dir):
    """
    Navigate to one meeting detail page (already-open browser session) and
    download the best IMC/IMD PDF found there.

    Args:
        context: Playwright BrowserContext
        page:    Playwright Page (will navigate away from current URL)
        info:    dict with keys 'title', 'bb_href'
        run_dir: directory to write the PDF into

    Returns:
        dict {'pdf_path', 'meeting_url', 'as_of_hint'} on success, or None.
    """
    import re as _re

    bb_href  = info['bb_href']
    full_url = bb_href if bb_href.startswith('http') else _BASE_DOMAIN + bb_href

    logger.info(f'Processing meeting: {info["title"]!r}')
    try:
        page.goto(full_url, wait_until='domcontentloaded', timeout=60_000)
    except Exception as exc:
        logger.warning(f'  Navigation failed: {exc}')
        return None

    try:
        page.wait_for_load_state('networkidle', timeout=30_000)
    except Exception:
        pass

    try:
        page.wait_for_selector('.field--name-field-provus-board-book', timeout=15_000)
    except Exception:
        logger.warning(f'  Board Books container not found')

    meeting_url = page.url

    # Collect board-book links
    all_links = []
    bb_container = page.locator('.field--name-field-provus-board-book')
    if bb_container.count() > 0:
        link_els = bb_container.first.locator('a')
        for j in range(link_els.count()):
            lnk   = link_els.nth(j)
            href  = lnk.get_attribute('href') or ''
            title = lnk.inner_text().strip()
            if href and title:
                all_links.append((href, title))

    if not all_links:
        logger.info(f'  No links on {meeting_url}')
        return None

    scored         = sorted(all_links, key=lambda x: _score_imc_link(x[1]), reverse=True)
    best_href, best_title = scored[0]

    if _score_imc_link(best_title) == 0:
        if len(all_links) > 1:
            # Multiple links but none match IMC keywords — not an investment meeting.
            logger.info(f'  No IMC keyword match among {len(all_links)} links — skipping')
            return None
        # Single link with no IMC keyword: February meetings use one combined board
        # book with no separate IMC label but still contain the investment table.
        logger.info(f'  No IMC keyword but only 1 link — attempting: {best_title!r}')

    logger.info(f'  Selected: {best_title!r} → {best_href}')

    # Keep original_href as-is (relative) for the page click selector.
    original_href = best_href

    if not best_href.startswith('http'):
        best_href = _BASE_DOMAIN + best_href

    filename  = best_href.split('/')[-1].split('?')[0] or 'board_book.pdf'
    dest_path = os.path.join(run_dir, filename)

    # Skip if already on disk (e.g. two meetings share the same PDF)
    if os.path.exists(dest_path) and os.path.getsize(dest_path) >= 50_000:
        logger.info(f'  Already downloaded: {filename}')
        return {'pdf_path': dest_path, 'meeting_url': meeting_url, 'as_of_hint': info['title']}

    if not best_href.lower().endswith('.pdf'):
        logger.warning(f'  Non-PDF URL ({best_href}) — skipping')
        return None

    if not _try_download_pdf(context, page, original_href, best_href, filename, dest_path, meeting_url):
        logger.warning(f'  All download methods failed for {best_href}')
        return None

    return {'pdf_path': dest_path, 'meeting_url': meeting_url, 'as_of_hint': info['title']}


def download_backfill(existing_quarters):
    """
    Download PDFs for every meeting on the archive that is not already fully
    covered by `existing_quarters`.

    Strategy:
    - One browser session, kept open for all meeting navigations.
    - Year-skip: if master has Q3 and Q4 of year Y, skip all year-Y meetings.
    - IMC-skip: if no IMC keyword matches on the meeting page, skip silently.
    - Duplicate-skip: if extracted quarter is already in master (checked by
      caller after extraction), the caller simply ignores the result.

    Args:
        existing_quarters: iterable of quarter strings already in master
                           e.g. ['2022-Q3', '2022-Q4', ..., '2024-Q4']

    Returns:
        list of dicts {'pdf_path', 'meeting_url', 'as_of_hint'}
    """
    import re as _re

    existing  = set(existing_quarters)
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    run_dir   = os.path.join(config.DOWNLOAD_DIR, f'backfill_{timestamp}')
    os.makedirs(run_dir, exist_ok=True)

    pw = browser = context = page = None
    results = []

    try:
        pw, browser, context, page = _build_page()

        logger.info(f'Navigating to {config.BASE_URL}')
        page.goto(config.BASE_URL, wait_until='networkidle', timeout=60_000)
        _human_delay(1.5, 2.5)

        meeting_blocks = page.locator('.past-meeting')
        total = meeting_blocks.count()
        logger.info(f'Found {total} past-meeting blocks on archive page')

        # Collect all candidate meetings first (while still on archive page)
        candidates = []
        for i in range(total):
            block = meeting_blocks.nth(i)
            try:
                date_link = block.locator('.meeting-date a').first
                href      = date_link.get_attribute('href') or ''
                title     = date_link.inner_text().strip().replace('\n', ' ')
            except Exception:
                continue

            bb = block.locator('.views-field-field-provus-board-book')
            if bb.count() == 0:
                continue
            bb_text = bb.first.inner_text().strip().lower()
            if 'board' not in bb_text:
                continue

            try:
                bb_a    = bb.first.locator('a').first
                bb_href = bb_a.get_attribute('href') or href
            except Exception:
                bb_href = href

            # Extract year from title + href
            y_match = _re.search(r'20(\d{2})', title + ' ' + href)
            year    = int('20' + y_match.group(1)) if y_match else None

            candidates.append({'title': title, 'bb_href': bb_href, 'year': year})

        logger.info(f'Candidate meetings with board books: {len(candidates)}')

        # Filter: skip years already fully covered in master
        to_process = []
        for info in candidates:
            y = info['year']
            if y and _year_can_be_skipped(y, existing):
                logger.info(f'  Skipping {info["title"]!r} — year {y} fully in master')
            else:
                to_process.append(info)

        logger.info(f'Meetings to visit after year-skip filter: {len(to_process)}')

        # Visit each remaining meeting and download
        for info in to_process:
            dl = _collect_pdf_from_meeting_page(context, page, info, run_dir)
            if dl:
                results.append(dl)
            _human_delay(1.5, 3.0)

    finally:
        for obj in (page, context, browser):
            if obj:
                try:
                    obj.close()
                except Exception:
                    pass
        if pw:
            try:
                pw.stop()
            except Exception:
                pass

    logger.info(f'Backfill scraping complete: {len(results)} PDFs collected')
    return results


# ── Public entry point ────────────────────────────────────────────────────────

def download():
    """
    Download the best IMC/IMD board book PDF.

    If config.TARGET_DATE is None  → latest available meeting.
    If config.TARGET_DATE is 'YYYY' → latest meeting in that year.
    If config.TARGET_DATE is 'YYYY-QN' → meeting in that specific quarter.

    Returns:
        {
            'pdf_path':    absolute path to the downloaded PDF file,
            'meeting_url': URL of the meeting detail page,
            'as_of_hint':  date string from the meeting title (not authoritative),
        }
    """
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    run_dir   = os.path.join(config.DOWNLOAD_DIR, timestamp)
    os.makedirs(run_dir, exist_ok=True)

    target_year    = None
    target_quarter = None
    if config.TARGET_DATE:
        parts = config.TARGET_DATE.split('-')
        target_year    = parts[0] if parts else None
        target_quarter = parts[1] if len(parts) > 1 else None

    pw = browser = context = page = None
    try:
        pw, browser, context, page = _build_page()

        # ── Step 1: Archive page ──────────────────────────────────────────────
        logger.info(f'Navigating to {config.BASE_URL}')
        page.goto(config.BASE_URL, wait_until='networkidle', timeout=60_000)
        _human_delay(1.5, 2.5)

        # ── Step 2: Find target meeting ───────────────────────────────────────
        meeting_blocks = page.locator('.past-meeting')
        count = meeting_blocks.count()
        logger.info(f'Found {count} past-meeting blocks on archive page')

        meeting_path = None
        as_of_hint   = None
        bb_link_href = None   # href of the Board Books link in the archive

        for i in range(count):
            block = meeting_blocks.nth(i)
            try:
                date_link = block.locator('.meeting-date a').first
                href  = date_link.get_attribute('href') or ''
                title = date_link.inner_text().strip().replace('\n', ' ')
            except Exception:
                continue

            if target_year or target_quarter:
                if not _meeting_matches_filter(href, title, target_year, target_quarter):
                    continue

            # Check whether this meeting has a Board Books link
            bb = block.locator('.views-field-field-provus-board-book')
            if bb.count() == 0:
                continue
            bb_text = bb.first.inner_text().strip().lower()
            if 'board' not in bb_text:
                continue

            # Capture the Board Books link href (may differ from meeting date href)
            try:
                bb_a = bb.first.locator('a').first
                bb_link_href = bb_a.get_attribute('href') or href
            except Exception:
                bb_link_href = href

            path = href.replace(_BASE_DOMAIN, '') if href.startswith(_BASE_DOMAIN) else href
            logger.info(f'Selected meeting: {title!r} → {path}')
            meeting_path = path
            as_of_hint   = title
            break

        if not meeting_path:
            raise RuntimeError('Could not find a meeting with Board Books in the archive')

        # ── Step 3: Navigate to meeting detail page ───────────────────────────
        # Resolve the navigation URL (Board Books link or meeting date link)
        nav_path = bb_link_href or meeting_path
        full_url = nav_path if nav_path.startswith('http') else _BASE_DOMAIN + nav_path

        # Try to click the link naturally from the archive page
        nav_succeeded = False
        try:
            # XPath: any <a> on the current page whose href contains the meeting path
            # and whose text mentions "Board Books"
            rel_path = nav_path.replace(_BASE_DOMAIN, '')
            xpath = (
                f"//a[contains(@href, '{rel_path}')]"
                "[contains(normalize-space(.), 'Board Books') or "
                "contains(normalize-space(.), 'board')]"
            )
            bb_el = page.locator(f'xpath={xpath}').first
            if bb_el.count() > 0 or bb_el.is_visible():
                bb_el.scroll_into_view_if_needed()
                _human_delay(0.5, 1.2)
                bb_el.click()
                nav_succeeded = True
                logger.info('Clicked Board Books link from archive')
        except Exception:
            pass

        if not nav_succeeded:
            logger.info(f'Direct navigation to: {full_url}')
            page.goto(full_url, wait_until='domcontentloaded', timeout=60_000)

        # Wait for the meeting detail page to fully render
        try:
            page.wait_for_load_state('networkidle', timeout=30_000)
        except Exception:
            logger.warning('networkidle timeout; continuing with current page state')

        # Wait specifically for the Board Books container
        try:
            page.wait_for_selector(
                '.field--name-field-provus-board-book',
                timeout=15_000,
            )
            logger.info('Board Books container found on meeting page')
        except Exception:
            logger.warning('Board Books container did not appear within 15 s')

        meeting_url = page.url
        logger.info(f'On meeting page: {meeting_url}')

        # ── Step 4: Find best IMC/IMD PDF link ───────────────────────────────
        all_links = []

        bb_container = page.locator('.field--name-field-provus-board-book')
        if bb_container.count() > 0:
            link_els = bb_container.first.locator('a')
            n = link_els.count()
            for j in range(n):
                lnk   = link_els.nth(j)
                href  = lnk.get_attribute('href') or ''
                title = lnk.inner_text().strip()
                if href and title:
                    all_links.append((href, title))

        if not all_links:
            # Fallback: any anchor containing .pdf anywhere on the page
            pdf_els = page.locator('a[href*=".pdf"]')
            for j in range(pdf_els.count()):
                lnk   = pdf_els.nth(j)
                href  = lnk.get_attribute('href') or ''
                title = lnk.inner_text().strip()
                if href:
                    all_links.append((href, title or href.split('/')[-1]))

        if not all_links:
            raise RuntimeError(f'No board-book links found on {meeting_url}')

        logger.info(f'Board book links found: {len(all_links)}')
        for href, title in all_links:
            logger.info(f'  [{_score_imc_link(title):2d}] {title!r} → {href}')

        scored = sorted(all_links, key=lambda x: _score_imc_link(x[1]), reverse=True)
        best_href, best_title = scored[0]

        if _score_imc_link(best_title) == 0:
            if len(all_links) == 1:
                logger.info(f'Single board book (no IMC match); using it: {best_title!r}')
            else:
                logger.warning(
                    f'No IMC keyword match among {len(all_links)} links; '
                    f'best candidate: {best_title!r}'
                )

        logger.info(f'Selected: {best_title!r} → {best_href}')

        # ── Step 5: Download the PDF ──────────────────────────────────────────
        # Keep original_href (relative) for the click selector.
        original_href = best_href

        if not best_href.startswith('http'):
            best_href = _BASE_DOMAIN + best_href

        filename  = best_href.split('/')[-1].split('?')[0] or 'board_book.pdf'
        dest_path = os.path.join(run_dir, filename)

        if not best_href.lower().endswith('.pdf'):
            raise RuntimeError(
                f'Selected link is not a PDF: {best_href} — '
                'check IMC_KEYWORDS or inspect the meeting page manually'
            )

        if not _try_download_pdf(
            context, page, original_href, best_href, filename, dest_path, meeting_url
        ):
            raise RuntimeError(f'All download methods failed for {best_href}')

        logger.info(f'Scraper complete: {dest_path}')
        return {
            'pdf_path':    dest_path,
            'meeting_url': meeting_url,
            'as_of_hint':  as_of_hint or '',
        }

    finally:
        for obj in (page, context, browser):
            if obj:
                try:
                    obj.close()
                except Exception:
                    pass
        if pw:
            try:
                pw.stop()
            except Exception:
                pass
