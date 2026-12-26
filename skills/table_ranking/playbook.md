# Skill: Tables, Rankings, Calculations

1. Locate the underlying dataset or official table (HTML table, CSV/TSV, XLSX, PDF). `web_fetch` saves table-like or binary files under `downloads/`; use `run_python` to inspect them.
2. For PDFs, search/extract text and tables; for XLSX, parse all sheets with zip+xml if pandas/openpyxl are unavailable. For HTML tables, confirm row count and header meanings.
3. Verify units, currencies, population basis, date ranges, ties, and whether bounds are inclusive. Convert units only when needed and keep precision.
4. Write a short Python script to filter/sort/sum/rank and print the exact qualifying rows; never eyeball a large table.
5. Cross-check the computed result against the question's wording (e.g., "as of 2020", "excluding", "at least") and report the required format.
6. For counts over a date window on a paginated list: use the date stamps on known pages to estimate the page range, batch-fetch up to 4 consecutive pages per call (or inspect saved HTML), then use Python to filter dates inclusively and count qualifying rows. Do not guess a count from a single page or switch to a different list unless that list actually covers the requested period/category.