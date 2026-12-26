# Skill: Image / Attachment Clues

Use this playbook when the prompt mentions an image, screenshot, poster, chart, or attachment, or when a page's answer is contained in an image.

1. **Mine the prompt and page HTML first.** Extract every proper noun, organization, event, document type, number, title, date, filename/caption, image URL, `alt`/`title` text, and embedded JSON field. Related captions or post text often point to the exact image.
2. **Download and inspect the image with code — not guessing.** `web_fetch` saves image URLs into `downloads/` and returns the path plus dimensions. Do not claim image content you did not extract.
   - **Screenshot / ranking / table / profile image:** run
     `import ocr; print(ocr.ocr_image('downloads/xxx.jpg'))`
     via `run_python` (the `ocr` helper is on PYTHONPATH). It returns OCR lines with coordinates/confidence. If lines are truncated/mixed with side art, retry with a crop fraction tuple, e.g. `ocr.ocr_image('downloads/xxx.jpg', crop=(0.25, 0.15, 0.75, 0.9))`. Try a tighter or wider crop based on the reported coordinates and image dimensions; pick the coherent result.
     - If a key name/value is blurry, low-confidence, or looks like a garbled character, check whether the image URL has a size segment (`small`/`middle`/`thumbnail`) and fetch the corresponding `large`/`mw2000`/`original` URL, then OCR the larger image and compare the coherent result.
   - **Line chart / scatter / diagram:** first run the reusable helper:
     `import chart; print(chart.analyze_chart('downloads/xxx.png', x_values=[1,2,3], x_range=(0,30)))`
     via `run_python`. It detects the plot box, HSV-clusters colored series, samples curve y positions at requested x values (or evenly spaced fractions), and prints which series is above at each sample. `x_range` means the values at the first and last detected x-axis tick (e.g. ticks 0,5,10,15,20,25,30 → `x_range=(0,30)`); use `x_values=[...]` for the exact axis positions the question asks about. For legend/axis text, crop those strips and pass them to `ocr_image` (the helper also attempts legend-corner OCR). Use custom PIL/numpy only when the helper reports no colored series or an unusual chart type.
   - **Local file attachments:** check the workspace (`list_files`) and pass the local path directly to the same helpers.
3. **If OCR is noisy or unavailable, combine evidence.** Use HTML text, search snippets, surrounding posts, official tables, and the image's captions; do not fabricate an unreadable name/number. Try OCR once with a better crop or larger image variant before falling back.
4. **Search with the rarest combined terms.** Use 2–4 queries in one batch: organization/event + distinctive caption/title; exact quoted phrase; official domain; alternate language. Example pattern: `organization/event + key topic + requested attribute`.
5. **Verify the candidate entity, then answer requested fields.** Match all textual clues against official/primary pages or reliable snippets. For ranking screenshots, inspect the top-ranked row/crop carefully (top entry in the relevant time period/section), and do not substitute an older post's image.
6. Output only the requested answer fields in order, with no explanation; preserve exact names, capitalization, spelling, and units.