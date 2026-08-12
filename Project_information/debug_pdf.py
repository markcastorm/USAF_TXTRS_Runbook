"""
debug_pdf.py — Dump everything fitz sees on the target table page.
Usage: python debug_pdf.py <pdf_path>
"""
import sys, os, fitz

TABLE_KEYWORDS = [
    'asset allocation compliance',
    'asset allocation detail',
    'investment exposure',
    'total fund',
    'global equity',
]

def find_page(doc):
    for i in range(len(doc)):
        flat = ' '.join(doc[i].get_text().lower().split())
        hits = sum(1 for k in TABLE_KEYWORDS if k in flat)
        if hits >= 3:
            return i
    return None

def main():
    path = sys.argv[1] if len(sys.argv) > 1 else None
    if not path:
        print("Usage: python debug_pdf.py <pdf_path>")
        sys.exit(1)

    doc = fitz.open(path)
    pg  = find_page(doc)
    if pg is None:
        print("Table page NOT FOUND")
        sys.exit(1)

    print(f"\n=== PDF: {os.path.basename(path)} — {len(doc)} pages ===")
    print(f"=== Table page: {pg+1} ===\n")

    page = doc[pg]

    # --- 1. Word-level extraction sorted by (y, x) ---
    # Each word: (x0,y0,x1,y1, text, block_no, line_no, word_no)
    print("--- WORDS grouped by row (y-band=4px) ---")
    words = page.get_text("words")
    ROW_TOL = 4   # pixels: words within 4px vertically = same row

    rows_raw = {}
    for w in words:
        x0,y0,x1,y1,text = w[0],w[1],w[2],w[3],w[4]
        band = round(y0 / ROW_TOL) * ROW_TOL
        rows_raw.setdefault(band, []).append((x0, text))

    for band in sorted(rows_raw):
        row_words = sorted(rows_raw[band], key=lambda r: r[0])
        texts = [t for _, t in row_words]
        print(f"  y~{band:5.0f}  {texts}")

    # --- 2. fitz find_tables ---
    print("\n--- fitz.find_tables() ---")
    tbls = page.find_tables()
    if not tbls or not tbls.tables:
        print("  NO TABLES FOUND")
    else:
        for ti, tbl in enumerate(tbls.tables):
            print(f"\n  Table {ti}: {tbl.row_count} rows x {tbl.col_count} cols  bbox={tbl.bbox}")
            rows = tbl.extract()
            for ri, row in enumerate(rows):
                print(f"    Row {ri:3d}: {row}")

    doc.close()

if __name__ == '__main__':
    main()
