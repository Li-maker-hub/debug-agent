# Skill: Official Document & Numbered Publication Lookup

## when_to_use
Use when the task concerns an official document, standard number, regulation clause, government notice, specification, or numbered publication and asks for a specific clause, date, or value.

## steps
1. Identify the exact issuing body/domain and document identifier from the question. Prefer the official site directly with a targeted query.
2. Open the official document itself with `web_fetch` (HTML or PDF) instead of trusting a search snippet.
3. If asked for a numbered section/item/paragraph, locate that numbering in the raw text and read its full line, including any parenthetical date or note. Section numbers can differ from table-of-contents anchors.
4. If the official URL is blocked, try an alternative official mirror or official PDF link before giving up; do not retry the same blocked URL repeatedly.
5. If the prompt mentions an attachment or image that is not actually present in the workspace, do not scan unrelated filesystem paths or invent a plausible number. Use only textual clues present in the prompt; if those do not support a value, report the missing evidence honestly.
6. Return only the requested value in the exact requested format and order.

## completion_criteria
The answer is quoted or directly supported by the official document (or an official mirror) and matches the requested clause, date, or value.

## exit_criteria
Stop once the requested official value is verified. If the official sources remain inaccessible after trying an official alternative, report the missing evidence rather than guessing.

## anti_patterns
- Do not answer from a search snippet when the official document is fetchable.
- Do not confuse a table-of-contents anchor with the actual numbered clause.
- Do not scan unrelated files or invent a value when an attachment is absent.