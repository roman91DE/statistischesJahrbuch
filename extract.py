"""
Extract tables from Statistisches Jahrbuch Wiesbaden — Ortsbezirke chapter.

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

PDF_URL = "https://www.wiesbaden.de/medien/downloads/leben-in-wiesbaden/amt-12/12_Ortsbezirke_Auszug_Statistisches_Jahrbuch-V1.pdf"

cwd = Path(__file__).parent
tmp_dir = cwd / "tmp"
out_dir = cwd / "output" / "tables"
tmp_dir.mkdir(exist_ok=True, parents=True)
out_dir.mkdir(exist_ok=True, parents=True)

pdf_path = tmp_dir / "ortsbezirke.pdf"

# Download PDF if not already present
if not pdf_path.exists():
    print("Downloading PDF...")
    resp = requests.get(PDF_URL, stream=True)
    resp.raise_for_status()
    pdf_path.write_bytes(resp.content)
    print(f"Saved to {pdf_path}")
else:
    print(f"Using cached PDF at {pdf_path}")

YEAR_PAT = re.compile(r"^(20\d\d)$")        # 2000-2099 column headers
FOOTNOTE_ROW_PAT = re.compile(r"^\d+\)$")  # standalone "1)", "2)" etc.
ORPHAN_NUM_PAT = re.compile(r"^\d{1,3}$")  # bare page numbers like "8", "72"
DATE_PREFIX_PAT = re.compile(r"^\d{1,2}\.\d{2}\.$")  # "31.12.", "30.09." etc.

# Words that indicate a label continues on the next line
CONTINUATION_ENDINGS = frozenset(
    "für und oder mit von nach zu der die das des dem den"
    " sowie ab bis je".split()
)

# Row-level patterns to drop
FOOTER_ROW_PATTERNS = [
    "Statistisches Jahrbuch",
    "Amt für Statistik",
    "Stadtforschung",
    "Copyright",
    "Wiesbaden 2025",
]
SOURCE_ROW_PATTERNS = [
    "Quelle:", "Quellen:", "Quelle ", "Quellen ",
    "Gliederung nach", "Zum Beispiel",
]


def is_noise_row(text: str) -> bool:
    return any(p in text for p in FOOTER_ROW_PATTERNS + SOURCE_ROW_PATTERNS)


def clean_table(df: pd.DataFrame) -> pd.DataFrame:
    """
    Post-process a raw extracted DataFrame:
    - Merge footnote-marker rows (standalone "1)", "2)") into the next row's label
    - Merge label-continuation rows (ending with connector word) into the next row's label
    - Drop orphan page numbers, footer rows, and source-citation rows
    """
    data_cols = [c for c in df.columns if c != "Merkmal"]

    def has_data(row: dict) -> bool:
        return any(str(row.get(c, "")).strip() for c in data_cols)

    rows = [dict(r) for _, r in df.iterrows()]

    # Pass 1: footnote markers → append to NEXT row's Merkmal
    i = 0
    while i < len(rows):
        m = str(rows[i]["Merkmal"]).strip()
        if FOOTNOTE_ROW_PAT.match(m) and not has_data(rows[i]) and i + 1 < len(rows):
            next_m = str(rows[i + 1]["Merkmal"]).strip()
            rows[i + 1]["Merkmal"] = f"{next_m} {m}".strip()
            rows.pop(i)
        else:
            i += 1

    # Pass 2: label lines ending with a connector word → merge into next row
    i = 0
    while i < len(rows):
        m = str(rows[i]["Merkmal"]).strip()
        last_word = m.rstrip(",").split()[-1].lower() if m.split() else ""
        if not has_data(rows[i]) and m and last_word in CONTINUATION_ENDINGS and i + 1 < len(rows):
            next_m = str(rows[i + 1]["Merkmal"]).strip()
            rows[i + 1]["Merkmal"] = f"{m} {next_m}".strip()
            rows.pop(i)
        else:
            i += 1

    # Pass 3: drop orphan numbers and noise rows
    result = []
    for row in rows:
        m = str(row["Merkmal"]).strip()
        combined = " ".join(str(v) for v in row.values())
        if ORPHAN_NUM_PAT.match(m) and not has_data(row):
            continue
        if is_noise_row(combined):
            continue
        result.append(row)

    if not result:
        return pd.DataFrame(columns=df.columns)
    return pd.DataFrame(result, columns=df.columns).reset_index(drop=True)


def slugify(text: str) -> str:
    """Convert a title string to a safe filename slug."""
    # Normalize German characters
    text = text.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    text = text.replace("Ä", "Ae").replace("Ö", "Oe").replace("Ü", "Ue")
    text = text.replace("ß", "ss")
    # Replace separators and spaces with underscores
    text = re.sub(r"[\s/\\]+", "_", text)
    # Keep only safe characters
    text = re.sub(r"[^\w\-]", "", text)
    # Collapse repeated underscores/hyphens and strip edges
    text = re.sub(r"[_\-]{2,}", "_", text).strip("_-")
    return text[:80]  # cap length


def extract_year_table(page) -> tuple[pd.DataFrame, str] | None:
    """
    Extract a time-series table from a page.

    Finds the year column headers, determines column boundaries by x-coordinate,
    then assigns each word to a column and groups by row (y-position).
    Returns (DataFrame, title_slug) or None.
    """
    words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
    if not words:
        return None

    # Find year-column header words
    year_words = [w for w in words if YEAR_PAT.match(w["text"])]
    if len(year_words) < 2:
        return None

    # The header years should all be at roughly the same y position
    # Pick the band with the most years
    year_tops = sorted(set(round(w["top"]) for w in year_words))
    best_top = max(year_tops, key=lambda t: sum(1 for w in year_words if abs(round(w["top"]) - t) < 5))
    header_years = [w for w in year_words if abs(w["top"] - best_top) < 5]
    header_years.sort(key=lambda w: w["x0"])

    if len(header_years) < 2:
        return None

    # Require at least 3 consecutive years (avoids false positives from historical years in text)
    year_ints = sorted(int(w["text"]) for w in header_years)
    if len(year_ints) < 3 or year_ints[-1] - year_ints[0] != len(year_ints) - 1:
        return None

    header_top = min(w["top"] for w in header_years)
    header_bottom = max(w["bottom"] for w in header_years)
    year_centers = [(w["x0"] + w["x1"]) / 2 for w in header_years]

    # Extract table title: lines between page header zone (y>40) and year-header area
    # Restrict to the label column area (left of where year columns start)
    title_x_limit = year_centers[0] - 20 if year_centers else float("inf")
    title_words = [
        w for w in words
        if 40 < w["top"] < header_top - 5
        and w["x0"] < title_x_limit
    ]
    if title_words:
        # Group by y-band, pick the band with the most words (the title line)
        y_bands: dict[int, list[str]] = defaultdict(list)
        for w in title_words:
            y_bands[round(w["top"] / 3) * 3].append(w["text"])
        title_band = max(y_bands, key=lambda k: len(y_bands[k]))
        title = " ".join(y_bands[title_band])
    else:
        title = ""

    # Look for date-prefix row directly above year headers (e.g. "31.12.", "30.09.")
    prefix_words = [
        w for w in words
        if header_top - 25 < w["top"] < header_top - 2
        and DATE_PREFIX_PAT.match(w["text"])
    ]
    if prefix_words:
        # Use the most common prefix (or the one closest to year centers)
        prefix_texts = [w["text"] for w in prefix_words]
        prefix = max(set(prefix_texts), key=prefix_texts.count)
        year_labels = [f"{prefix} {w['text']}" for w in header_years]
    else:
        year_labels = [w["text"] for w in header_years]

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

    # Collect data words (below header)
    data_words = [w for w in words if w["top"] > header_bottom]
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
    # Drop noise rows (footers, source citations)
    df = df[~df.apply(lambda r: is_noise_row(" ".join(str(v) for v in r)), axis=1)]
    df = df.reset_index(drop=True)

    df = clean_table(df)

    if len(df) < 2:
        return None
    return df, slugify(title)


# ── Main extraction loop ──────────────────────────────────────────────────────

total_tables = 0

with pdfplumber.open(pdf_path) as pdf:
    total_pages = len(pdf.pages)
    print(f"PDF has {total_pages} pages. Extracting tables...")

    for page_num, page in enumerate(pdf.pages, start=1):
        result = extract_year_table(page)
        if result is None:
            continue

        df, title_slug = result
        name = f"page_{page_num:03d}_{title_slug}" if title_slug else f"page_{page_num:03d}"
        csv_path = out_dir / f"{name}.csv"
        df.to_csv(csv_path, index=False, encoding="utf-8")
        total_tables += 1
        print(f"  Page {page_num}: {name}")

        if page_num % 50 == 0:
            print(f"  Processed page {page_num}/{total_pages}, {total_tables} tables so far")

print(f"\nDone. Extracted {total_tables} tables to {out_dir}/")
