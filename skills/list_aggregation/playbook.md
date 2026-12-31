# Skill: Complete & Precise List/Set Questions

## when_to_use
Use when the question asks for every qualifying object, a complete set, a count of qualifying items, or comparisons across multiple candidates.

## steps
1. **Authoritative full list first**: find the official table, category page, dataset, PDF appendix, or page that enumerates every member (not news summaries or partial screenshots).
2. **Crawl pagination without hitting sandbox walls (read before writing any crawler)**:
   - `run_python` has NO internet access (`requests`/`urllib.request`/`socket` are blocked) and `run_command` blocks network download tools and pipes/chaining. **Never try to loop over HTTP pages inside Python.** Also `pandas` and `openpyxl` are NOT installed.
   - Fetch pages with tools, parse locally:
     - Known/enumerable page URLs (`?page=1`..`N`, `/page/2`..): call `web_fetch(urls=[u1..u8])` in parallel batches of up to 8 (copy URL patterns from real links on the index page, never hand-invent subdomains), then run ONE `run_python` script using `bs4` on the saved files (`Saved:` paths) to parse all rows at once; verify first/last boundary pages so no qualifying row is missed.
     - Form-filtered lists (dropdowns/search forms on the site): use `web_fetch(url=..., post_data={"page": 1, "cat": "..."})` to submit POST form fields directly.
     - Non-uniform same-site links: use `crawl(url, max_pages=40, url_pattern="<regex for item pages only>")` (max 50 pages hard cap; a narrow `url_pattern` prevents sidebar/nav links from consuming the 50-page budget). Check its `index.json` and saved HTML files locally.
   - **Parsing CSV/XLSX/PDF lists**: `pymupdf`, `bs4`, `lxml` ARE installed. For `.xlsx` and `.csv` always call `import doc_tables; doc_tables.load_tables('<Saved path>')` (pure stdlib zipfile reader, no openpyxl/pandas needed) — never `import openpyxl` or `import pandas`. For long PDF appendices search all pages with `pymupdf` locally (or `doc_tables.pdf_tables(path, max_pages=50)`); note `ciphers.pdf_text` reads only 5 pages by default. If a big PDF `web_fetch` timed out, check `list_files` in `downloads/` first — the file may already be downloaded on disk.
3. Apply every stated constraint literally: dates/ranges (inclusive or exclusive), geography, role, ranking, qualifying years. Write each candidate against the checklist; exclude anyone failing one criterion.
4. Watch for aliases/duplicates and spelling variants; keep exact official names and required ordering.
5. If no single page contains the full set, combine multiple authoritative pages and verify borderline candidates individually.
6. Coverage self-check: 题面给出总条数但实际统计明显偏少时必须继续抓取。When the prompt gives a total count, print `parsed_count=<actual parsed count>` in the script and compare it with the stated total. If the stated total is greater than `parsed_count`, or `crawl` reports `limit_reached=true`, `failed>0`, or `pending>0` while needed pages are still missing, do not finalize a definite number. Prefer batched `web_fetch` following a stated URL pattern, or continue `crawl` with a `url_pattern`; inspect the crawl's `index.json` to confirm completeness before computing. Batch `web_fetch` results start with `BATCH_SUMMARY ok=K/N`: if `ok<N`, or a receipt contains a `4xx/5xx/ERR` status or `NEW_URL_NOT_IN_TRANSCRIPT`, some pages were not saved or a link was not copied from an earlier tool output. Re-extract accurate links from the index/source page and fetch only the missing URLs; do not finalize until the stated total is accounted for.
7. For local files or many pages, write one script that parses all saved files and prints only compact counts/totals rather than dumping raw pages turn by turn.

## completion_criteria
Every qualifying item appears with its exact name and attributes, every non-qualifying item is absent, and when the prompt states a total the parsed count and fetched-page coverage account for it.

## exit_criteria
Stop once the full set is verified and the requested fields are ready. If coverage remains incomplete after batched fetching and the missing pages are unavailable, report the limitation rather than inventing a complete count.

## anti_patterns
- Do not finalize a definite number when `parsed_count` is below the prompt's stated total or crawl pages are still pending/failed.
- Do not hand-write or guess URLs instead of copying them from prior tool output, and do not ignore `BATCH_SUMMARY` failures.
- Do not rely on snippets for a completeness question when the authoritative full table or list is available.