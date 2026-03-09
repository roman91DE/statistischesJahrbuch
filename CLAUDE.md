# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
uv run python extract.py   # run extraction
uv sync                    # install dependencies
```

The script auto-downloads the PDF on first run if `tmp/ortsbezirke.pdf` is missing.

## Architecture

Single-script pipeline: `extract.py` reads a PDF and writes one CSV per detected table to `output/tables/`.

**PDF source:** Statistisches Jahrbuch Wiesbaden — Ortsbezirke chapter. Tables have year column headers (e.g. `2024`, `2023`, ...) but data rows use whitespace alignment only — no grid lines. tabula-py and pdfplumber's lattice mode both fail; the script uses `extract_words()` with coordinate-based column assignment instead.

**Detection heuristic (`extract_year_table`):** A page is skipped unless it contains ≥3 consecutive year values (regex `^20\d\d$`) at the same y-position. This avoids false positives from historical year references in explanatory text. Pages with cross-sectional (non-time-series) tables are therefore skipped entirely.

**Column assignment:** Year header x-centers define column boundaries. Each word's center x is compared against these boundaries to assign it to a column. The leftmost column (`Merkmal`) captures row labels.

**Post-processing (`clean_table`):** Three passes over raw rows:
1. Footnote markers (e.g. `1)`) are prepended to the next row's label
2. Label continuation lines ending with connector words (`für`, `und`, `oder`, …) are merged into the next row
3. Orphan page numbers and noise rows (footers, `Quelle:` citations) are dropped

**Output naming:** `page_NNN_<title_slug>.csv` where the slug comes from the title line found between the page header zone and the year headers.

## Data format

Numbers remain as German-format strings: space as thousands separator (`151 366`), comma as decimal (`8,1`). Do not parse them to float without replacing these first.
