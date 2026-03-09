"""
Extract tables from Statistisches Jahrbuch Wiesbaden 2024.

Strategy:
- Pages with time-series tables have year column headers (2024, 2023, ...)
  detected from word coordinates. We use word positions to reconstruct columns.
- Other pages are skipped (TOC, explanatory text, images).
"""

from pathlib import Path
from collections import defaultdict
import re
import requests
import pdfplumber
import pandas as pd

PDF_URL = "https://www.wiesbaden.de/medien/downloads/leben-in-wiesbaden/amt-12/020-Statistisches-Jahrbuch-Gesamtausgabe-2024.pdf"

cwd = Path(__file__).parent
tmp_dir = cwd / "tmp"
out_dir = cwd / "output" / "tables"
tmp_dir.mkdir(exist_ok=True, parents=True)
out_dir.mkdir(exist_ok=True, parents=True)

pdf_path = tmp_dir / "jahrbuch.pdf"

# Download PDF if not already present
if not pdf_path.exists():
    print("Downloading PDF...")
    resp = requests.get(PDF_URL, stream=True)
    resp.raise_for_status()
    pdf_path.write_bytes(resp.content)
    print(f"Saved to {pdf_path}")
else:
    print(f"Using cached PDF at {pdf_path}")

YEAR_PAT = re.compile(r"^(20\d\d)$")  # Only 2000-2099 years as column headers

# Row-level footer patterns to drop after table is built
FOOTER_ROW_PATTERNS = [
    "Statistisches Jahrbuch",
    "Amt für Statistik",
    "Stadtforschung",
    "Copyright",
    "Wiesbaden 2025",
]


def is_footer_row(merkmal: str) -> bool:
    return any(p in merkmal for p in FOOTER_ROW_PATTERNS)


def extract_year_table(page) -> pd.DataFrame | None:
    """
    Extract a time-series table from a page.

    Finds the year column headers, determines column boundaries by x-coordinate,
    then assigns each word to a column and groups by row (y-position).
    """
    words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
    if not words:
        return None

    # Find year-column header words
    year_words = [w for w in words if YEAR_PAT.match(w["text"])]
    if len(year_words) < 2:
        return None

    # The header years should all be at roughly the same y position
    # Use the most common y-band
    year_tops = sorted(set(round(w["top"]) for w in year_words))
    # Pick the band with the most years
    best_top = max(year_tops, key=lambda t: sum(1 for w in year_words if abs(round(w["top"]) - t) < 5))
    header_years = [w for w in year_words if abs(w["top"] - best_top) < 5]
    header_years.sort(key=lambda w: w["x0"])

    if len(header_years) < 2:
        return None

    header_bottom = max(w["bottom"] for w in header_years)
    year_labels = [w["text"] for w in header_years]
    year_centers = [(w["x0"] + w["x1"]) / 2 for w in header_years]

    # Build column boundaries:
    # - Label column: 0 → midpoint before first year
    # - Year columns: between adjacent year centers, last extends to infinity
    gap = year_centers[1] - year_centers[0] if len(year_centers) > 1 else 50
    boundaries = [0.0]
    boundaries.append(year_centers[0] - gap / 2)
    for i in range(len(year_centers) - 1):
        boundaries.append((year_centers[i] + year_centers[i + 1]) / 2)
    boundaries.append(float("inf"))

    col_names = ["Merkmal"] + year_labels
    n_cols = len(col_names)

    # Require at least 3 consecutive years (avoids false positives from historical years in text)
    year_ints = sorted(int(w["text"]) for w in header_years)
    if len(year_ints) < 3 or year_ints[-1] - year_ints[0] != len(year_ints) - 1:
        return None

    # Collect data words (below header)
    data_words = [
        w for w in words
        if w["top"] > header_bottom
    ]
    if not data_words:
        return None

    # Group words into rows by snapped y-position
    rows_dict: dict[int, list] = defaultdict(list)
    for w in data_words:
        y_key = round(w["top"] / 2) * 2
        rows_dict[y_key].append(w)

    # Build table rows
    table_rows = []
    for y_key in sorted(rows_dict.keys()):
        row_words = sorted(rows_dict[y_key], key=lambda w: w["x0"])
        cells: dict[int, list[str]] = defaultdict(list)

        for w in row_words:
            cx = (w["x0"] + w["x1"]) / 2
            col_idx = n_cols - 1  # default to last column
            for i in range(len(boundaries) - 1):
                if boundaries[i] <= cx < boundaries[i + 1]:
                    col_idx = i
                    break
            cells[col_idx].append(w["text"])

        row = [" ".join(cells.get(i, [])).strip() for i in range(n_cols)]
        if any(c for c in row):
            table_rows.append(row)

    if len(table_rows) < 2:
        return None

    df = pd.DataFrame(table_rows, columns=col_names)

    # Drop entirely empty rows
    df = df[~df.apply(lambda r: all(v == "" for v in r), axis=1)]
    # Drop footer rows — check full row text since footer text may span cells
    def _is_footer_row(row: pd.Series) -> bool:
        combined = " ".join(str(v) for v in row)
        return is_footer_row(combined)
    df = df[~df.apply(_is_footer_row, axis=1)].reset_index(drop=True)

    return df if len(df) >= 2 else None


# ── Main extraction loop ──────────────────────────────────────────────────────

total_tables = 0

with pdfplumber.open(pdf_path) as pdf:
    total_pages = len(pdf.pages)
    print(f"PDF has {total_pages} pages. Extracting tables...")

    for page_num, page in enumerate(pdf.pages, start=1):
        df = extract_year_table(page)
        if df is None:
            continue

        csv_path = out_dir / f"page_{page_num:03d}.csv"
        df.to_csv(csv_path, index=False, encoding="utf-8")
        total_tables += 1

        if page_num % 50 == 0:
            print(f"  Processed page {page_num}/{total_pages}, {total_tables} tables so far")

print(f"\nDone. Extracted {total_tables} tables to {out_dir}/")
