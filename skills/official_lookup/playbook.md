# Skill: Official Document & Numbered Publication Lookup

1. Identify the exact issuing body/domain and document identifier from the question. Prefer the official site directly (e.g. `site:rfc-editor.org "RFC 1234"`, `site:gov ...`, `site:iso.org ...`).
2. Open the official document itself with `web_fetch` (HTML or PDF) instead of trusting a search snippet.
3. If asked for a numbered section/item/paragraph, locate that numbering in the raw text and read its full line, including any parenthetical date or note. Section numbers can differ from table-of-contents anchors.
4. If the official URL is blocked, try an alternative official mirror (e.g. `datatracker.ietf.org/doc/html/rfc...` for RFCs, official PDF link, or an authoritative archive) before giving up.
5. If the prompt mentions an attachment or image that is not actually present in the workspace, do not scan unrelated filesystem paths or invent a plausible number. Use only textual clues present in the prompt; if those do not support a value, report the missing evidence honestly.
6. Return only the requested value in the exact requested format/order.