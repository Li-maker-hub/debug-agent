# Skill: Complete & Precise List/Set Questions

## when_to_use
Use when the question asks for every qualifying object, a complete set, a count of qualifying items, or comparisons across multiple candidates.

## steps
1. Find the authoritative full list (official table, category page, dataset, PDF appendix, or a page that enumerates every member).
2. Read the full source with `web_fetch`; if it is a table/CSV/XLSX/PDF, inspect the actual rows rather than relying on search snippets. Use `run_python` on saved files to filter/sort. If the source is paginated, estimate the page range from page dates and fetch consecutive pages in batches; verify the first/last boundary pages so no qualifying row is missed.
3. Apply every stated constraint literally: dates/ranges (inclusive or exclusive), geography, role, ranking, qualifying years. Write each candidate against the checklist; exclude anyone failing one criterion.
4. Watch for aliases/duplicates and spelling variants; keep exact official names and required ordering.
5. If no single page contains the full set, combine multiple authoritative pages and verify borderline candidates individually.
6. Coverage self-check: 题面给出总条数但实际统计明显偏少时必须继续抓取。When the prompt gives a total count, print `parsed_count=<actual parsed count>` in the script and compare it with the stated total. If the stated total is greater than `parsed_count`, or `crawl` reports `limit_reached=true`, `failed>0`, or `pending>0` while needed pages are still missing, do not finalize a definite number. Prefer batched `web_fetch` following a stated URL pattern, or continue `crawl` with a `url_pattern`; inspect the crawl's `index.json` to confirm completeness before computing. Batch `web_fetch` results start with `BATCH_SUMMARY ok=K/N`: if `ok<N`, or a receipt contains a `4xx/5xx/ERR` status or `NEW_URL_NOT_IN_TRANSCRIPT`, some pages were not saved or a link was not copied from an earlier tool output. Re-extract accurate links from the index/source page and fetch only the missing URLs; do not finalize until the stated total is accounted for.
7. For local files or many pages, write one script that parses all files and prints only compact counts/totals rather than dumping raw pages turn by turn.

## completion_criteria
Every qualifying item appears with its exact name and attributes, every non-qualifying item is absent, and when the prompt states a total the parsed count and fetched-page coverage account for it.

## exit_criteria
Stop once the full set is verified and the requested fields are ready. If coverage remains incomplete after batched fetching and the missing pages are unavailable, report the limitation rather than inventing a complete count.

## anti_patterns
- Do not finalize a definite number when `parsed_count` is below the prompt's stated total or crawl pages are still pending/failed.
- Do not hand-write or guess URLs instead of copying them from prior tool output, and do not ignore `BATCH_SUMMARY` failures.
- Do not rely on snippets for a completeness question when the authoritative full table or list is available.