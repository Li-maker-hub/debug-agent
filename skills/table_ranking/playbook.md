# Skill: Tables, Rankings, Calculations

## when_to_use
Use when the task needs to read a table or dataset, compute statistics, sort/rank rows, compare values, convert units, or perform a simple calculation.

## steps
1. Locate the underlying dataset or official table (HTML table, CSV/TSV, XLSX, PDF). `web_fetch` saves table-like or binary files under `downloads/`; use `run_python` to inspect them.
2. For PDFs, extract tables with `import doc_tables; print(doc_tables.pdf_tables('downloads/x.pdf'))` (pdfplumber if installed, else pypdf coordinate clustering, else a plain-text hint — state when the grid is approximate). For XLSX, parse all sheets with zip+xml if pandas/openpyxl are unavailable, or call `doc_tables.load_tables('downloads/x.xlsx')`. For multiple CSV/XLSX files, `doc_tables.cross_summarize([...], key='ID')` prints per-file row/numeric summaries and key overlap counts; verify joins and duplicate keys with your own script. For HTML tables, confirm row count and header meanings.
3. Verify units, currencies, population basis, date ranges, ties, and whether bounds are inclusive. Convert units only when needed and keep precision.
4. Write a short Python script to filter/sort/sum/rank and print the exact qualifying rows; never eyeball a large table.
5. Cross-check the computed result against the question's wording (for example "as of 2020", "excluding", "at least") and report the required format.
6. For counts over a date window on a paginated list: use date stamps on known pages to estimate the page range, batch-fetch consecutive pages or inspect saved HTML, then use Python to filter dates inclusively and count qualifying rows. Do not guess a count from a single page or switch lists unless the new list covers the requested period/category.
7. When summing or counting event/log rows filtered through a joined lookup table, count each event row once: if the lookup table has duplicate ids, match the event against the set of matching lookup rows; never duplicate rows by join fan-out or silently overwrite with one arbitrary duplicate.

## completion_criteria
The calculation is performed by executed code on the authoritative data, the units/date bounds are verified, and the output matches the requested fields and format.

## exit_criteria
Answer as soon as the computed result is verified against the question's constraints. If the underlying table is unavailable or incomplete after verification, report the limitation instead of estimating.

## anti_patterns
- Do not eyeball sums, rankings, or counts from a large table or a single snippet.
- Do not ignore duplicate rows, units, date bounds, or inclusive/exclusive wording.
- Do not invent rows or columns missing from the source table.