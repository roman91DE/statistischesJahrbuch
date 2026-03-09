from pathlib import Path
import requests
import pandas as pd
import tabula


url = """https://www.wiesbaden.de/medien/downloads/leben-in-wiesbaden/amt-12/020-Statistisches-Jahrbuch-Gesamtausgabe-2024.pdf"""

cw_dir = Path().cwd()
tmp_dir = cw_dir / "tmp"
tmp_dir.mkdir(exist_ok=True, parents=True)


resp = requests.get(url=url)

print(
    "http status code: ",
    resp.status_code
)


f = tmp_dir / "jahrbuch.pdf"
f.write_bytes(resp.content)


tables = tabula.read_pdf(f, pages="all")

len(tables)

tables.sort(key=len, reverse=True)

tables[1]
