# Skill: Image / Attachment Clues

## when_to_use
Use when the prompt mentions an image, screenshot, poster, chart, or attachment, when the answer is contained in an image, or when OCR or chart inspection is needed to identify an entity or clue.

## steps
1. Mine the prompt and page HTML first. Extract every proper noun, organization, event, document type, number, title, date, filename/caption, image URL, `alt`/`title` text, and embedded JSON field. Related captions or post text often point to the exact image.
2. Download and inspect the image with code, not guessing. `web_fetch` saves image URLs into `downloads/` and returns the path plus dimensions. Do not claim image content you did not extract.
   - Screenshot / ranking / table / profile image: run
     `import ocr; print(ocr.ocr_image('<Saved path from this task>'))`
     via `run_python` (the `ocr` helper is on `PYTHONPATH`). It returns OCR lines with coordinates/confidence and automatically runs a relaxed second pass when the first finds no text (single-line titles, colored text, and short numeric labels are supported). Only if it still reports no confident text, retry AT MOST ONCE with a manual crop fraction tuple around the likely text area, for example `ocr.ocr_image('<Saved path>', crop=(0.25, 0.15, 0.75, 0.9))` — do not spend many rounds guessing crop coordinates.
     - If a key name/value is blurry, low-confidence, or looks garbled, check whether the image URL has a size segment (`small`/`middle`/`thumbnail`) and fetch the corresponding `large`/`mw2000`/`original` URL, then OCR the larger image and compare the coherent result.
   - Line chart / scatter / diagram: first run the reusable helper:
     `import chart; print(chart.analyze_chart('downloads/xxx.png', x_values=[1,2,3], x_range=(0,30)))`
     via `run_python`. It detects the plot box, clusters colored series, samples curve y positions at requested x values (or evenly spaced fractions), and prints which series is above at each sample. When OCR detects y-axis tick labels, it also prints `y_value_calibration`, calibrated `y_values_est` and per-series `extrema` (approximate axis values); use `chart.extract_chart_numbers(...)` for the same numbers as a Python dict. `x_range` means the values at the first and last detected x-axis tick; use `x_values=[...]` for the exact axis positions the question asks about. For legend/axis text, crop those strips and pass them to `ocr_image` (the helper also attempts legend-corner OCR). Use custom PIL/numpy only when the helper reports no colored series or an unusual chart type.
   - PDF / multi-file document attachments: use `import doc_tables; print(doc_tables.pdf_tables('downloads/report.pdf', max_pages=50))` for PDF table extraction and `doc_tables.cross_summarize([...], key='ID')` to summarize/join multiple CSV/XLSX files. For long PDFs (or when a PDF `web_fetch` timed out), first `list_files` on `downloads/` to find already-saved files, then search ALL pages locally with `pymupdf` (`import pymupdf` is installed) — `ciphers.pdf_text` defaults to only 5 pages. For local `.xlsx`/`.csv` parsing call `doc_tables.load_tables('<path>')` (stdlib zipfile based); `pandas` and `openpyxl` are NOT installed in `run_python`, never import them, and never run network `requests` inside `run_python` (use `web_fetch` URLs first). If PDF grid extraction says optional libraries are missing, fall back to `pymupdf` text by page and say the grid is approximate.
   - Attachment input contract (runner URLs, not workspace files): attachments arrive as URLs in the prompt (`![附件 N](...)` / `[附件 N](...)` and `Task attachments` block). Fetch the exact URL from THIS prompt via `web_fetch` first and pass its `Saved:` path to the helpers. Never use `list_files` to hunt for substitutes from earlier tasks, and never read files tagged `[leftover ...]`. `web_fetch` verifies images with PIL: if it returns `ERROR ... NOT a valid image` or `FETCH FAILED (unresolved redirect)`, the link expired or returned an HTML page — do NOT retry the same broken URL repeatedly or OCR fake files; re-copy the exact prompt URL once or find an alternate image URL on the source page. For non-image binary attachments (`kind=binary`), read raw bytes with `open(path, 'rb').read()`.
   - JavaScript-heavy or interactive pages (tabs, forms, content loaded after click/scroll): use the `browser` tool (`action=open`, then `click`/`type`/`scroll`/`extract`/`close`) instead of static `web_fetch`; saved HTML/screenshots land in `downloads/`. If it returns `ERROR: browser unavailable`, continue with `web_fetch` and do not retry the browser.
3. If OCR is noisy or unavailable, combine evidence: use HTML text, search snippets, surrounding posts, official tables, and image captions; do not fabricate an unreadable name/number. Try OCR once with a better crop or larger image variant before falling back.
4. Search with the rarest combined terms. Use complementary queries in one batch: organization/event plus distinctive caption/title, exact quoted phrase, official domain, and alternate language.
5. Verify the candidate entity, then answer requested fields. Match all textual clues against official/primary pages or reliable snippets. For ranking screenshots, inspect the top-ranked row/crop carefully and do not substitute an older post's image.
6. When the HTML text already contains the required value, do not OCR product thumbnails, logos, or icons; inspect images only when the prompt asks about image content or the text lacks the value.

## completion_criteria
The requested value is extracted from an actually inspected image (OCR/chart/crop) or corroborated textual source, and it matches every clue in the prompt.

## exit_criteria
Answer once the candidate and requested fields are supported. If OCR remains unreadable after a better crop/larger image attempt and textual sources do not resolve it, report uncertainty with the missing clue instead of guessing.

## anti_patterns
- Do not claim image content without running OCR, chart analysis, or pixel inspection on the saved file.
- Do not guess a blurred name/number or fabricate an entity from partial OCR.
- Do not waste rounds OCR-ing decorative images when the HTML already states the requested value.