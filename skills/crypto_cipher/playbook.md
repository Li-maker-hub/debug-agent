# Skill: Cryptography / Classical Cipher / Encoding / Password Puzzles

## when_to_use
Use for any task involving 密码/密文/加密解密/编码/哈希/压缩包/隐写/CTF-like data, including password-protected PDF/archive or encoding puzzles.

## steps

### Top rules (read first; these resolve all workflow choices)

1. **Input hygiene (URL attachments vs shared workspace)**: fetch attachment URLs from THIS prompt (`[附件 N](url)` / `Task attachments`) with `web_fetch` first and use the returned `Saved:` path. Never scan the workspace with `list_files`/`os.walk` to hunt for old files, never read files tagged `[leftover ...]`, `agent_trace.jsonl`, or `.hb_run_*` files. For binary attachments (`kind=binary`, `.bin`, `.img`, `.enc`), read raw bytes with `open(path, 'rb').read()` — never decode binary ciphertext as utf-8 text.
2. **Sandbox & helper environment**: strict `run_python` blocks `requests`/`urllib`/`socket` and does NOT have `cryptography` or `pandas`; PyCryptodome IS available as `Crypto` (AES/ARC4/RSA primitives) and `ciphers` is on `PYTHONPATH` as `import ciphers as C`. `analyze_blob`, `solve_classical`, and `try_decodings` expect **text (`str`)** — passing raw `bytes` calls `str(b'...')` and corrupts data; convert to `str` first. Byte-native helpers (`single_byte_xor_bruteforce`, `xor_bytes`, `file_magic`) accept `bytes` directly. Do not explore with `dir(C)`/`inspect.getsource` — use the table below. Never hand-roll protocols when a helper exists（禁止手写 RC4 / Base64 / zip 解压协议）. Use existing helpers for PDF (`pdf_text`, `pdf_unlock`, `pdf_crack`), zip (`zip_crack`), hashes (`identify_hash`, `hash_crack`), AES (`aes_decrypt`), RSA (`rsa_decrypt_small`), JWT (`jwt_decode`), stego (`strings_from_file`, `extract_embedded_zip`, `lsb_extract`). Limitations: 不支持 bcrypt / rar / 7z 破解（`identify_hash` only identifies bcrypt, does not crack it）.
3. **Never decode in your head — let tools produce and VERIFY candidates**: always run Python to decode. Do NOT answer from a brute-force candidate just because it is ranked #1 or "looks readable" (short Caesar/Vigenere/XOR outputs often have plausible-looking Top-1 false positives, and decoding only ONE base64 layer of a multi-layer payload looks like normal ASCII text).
   - **Submit immediately (next message)** ONLY when your tool output gives a verified result: `analyze_blob` returns non-empty `top_verified` (or `extracted_flag` when the prompt asks for a flag), OR `verify_plaintext_candidate` on your decoded string returns `verified=True` and it directly answers the question in the requested format.
   - **Keep solving in the SAME script / next 1 script** when `verified` is False or no `top_verified` was found: decode the NEXT base64/hex layer, try the next candidate method from the table, expand key/password candidates from prompt nouns/dates (`C.mutate_candidates`), or run `solve_classical` with wider `time_limit`. Cap at **1–3 `run_python` calls total** (pass explicit `timeout=40` when running heavy solvers so code is not killed early).
4. **PDF / password-protected files**: `C.pdf_text(path)` only reads the **first 5 pages by default** — for long PDFs pass `max_pages=50` or open with `import pymupdf; doc=pymupdf.open(path)` and search page text with keywords locally. Unlock with `C.pdf_unlock(path, candidates)` or `C.pdf_crack(path, candidates)` then `C.pdf_text(path, password=pw, max_pages=50)`. Build password candidates from prompt/web names, years, and leetspeak via `C.mutate_candidates(words, years)`, not blind guesses.
5. **Final formatting**: output ONLY the requested value (plaintext, key, shift, or asked field from decrypted text), never a `method`/`score` dump. Strip `b'...'` repr (copy `clean_text` or `extracted_flag` instead), quotes, and explanation prose unless explanation is requested. Preserve exact spacing/case required by the prompt. Do not call `web_search` for self-contained local ciphertext.

### Mystery payload triage (scheme not named)

`analyze_blob` decodes up to 3 nested Base64/Hex layers automatically (e.g. base64(base64(text))), tries compression, hint-derived XOR/RC4, and bounded classical solvers, and returns `top_verified` (first candidate passing strict language/format/residual-encoding checks) and per-candidate `verified` / `verify_reason` / `clean_text`.

```python
import ciphers as C
s = """<exact ciphertext string, without any label prefix>"""
question = """<full question text>"""
res = C.analyze_blob(s, hint=question)
print(res.get("summary"))
if res.get("extracted_flag") and ("flag" in question.lower()):
    print("FLAG_CANDIDATE:", res["extracted_flag"])
print("TOP_VERIFIED:", repr(res.get("top_verified", "")))
for c in res.get("candidates", [])[:5]:
    print(c.get("verified"), c.get("method"), c.get("verify_reason", "")[:60], repr(c.get("clean_text", "")[:140]))
# Fallback ONLY if top_verified is empty:
if not res.get("top_verified"):
    for r in C.solve_classical(s, time_limit=10, top=5):
        print("SC:", r.get("verified"), r.get("method"), r.get("key"), repr(r.get("clean_text", "")[:140]))
    # Or check your own manual decode candidate cleanly (also strips b'...'):
    # print(C.verify_plaintext_candidate(my_decoded_candidate, runner_up_text=""))
```

- If `top_verified` is non-empty (or `extracted_flag` for flag questions) and matches the asked field, **answer immediately in your next message** without extra tool rounds.
- If `top_verified` is empty and `res["likely_encrypted"]` is True (high-entropy, no magic), do NOT fabricate numbers/keys: check whether a key/password hint is in the prompt or linked attachment once; if still unsolved after budget, answer honestly rather than guessing a brute-force Top-1 string.

### Binary / file attachment handling

```python
import ciphers as C
path = "<Saved: path from this task's web_fetch>"
raw = open(path, "rb").read()
print(len(raw), C.file_magic(raw), raw[:32].hex())
# ZIP: pw = C.zip_crack(path, candidates) -> zipfile.ZipFile(path).read(name, pwd=pw.encode())
# PDF: pw = C.pdf_unlock(path, candidates) -> C.pdf_text(path, password=pw or "", max_pages=50)
# Unknown single-byte XOR on raw bytes: C.single_byte_xor_bruteforce(raw, top=5)
```

### Named cipher quick reference

| Cipher | Call | Key / output field |
|---|---|---|
| Caesar / Affine / Atbash / ROT13 | `C.caesar_candidates(t, top=3)` / `C.affine_candidates(t, top=3)` / `C.atbash_text(t)` / `C.rot13(t)` — verify pick with `C.verify_plaintext_candidate(txt)` | `shift` / `key` ("a,b") / verified plaintext |
| Vigenere (unknown key) | `C.vigenere_crack(t, top=5, time_limit=8)` (known key: `C.periodic_decrypt(t, key, "vigenere")`) | `key`, `plaintext` (check `verified`) |
| Beaufort / Variant / Gronsfeld / Porta | `C.beaufort_crack(t, top=6, time_limit=10)` / `C.gronsfeld_crack(t, top=5, time_limit=8)` / `C.porta_crack(t, top=5, time_limit=8)` | `key`, `plaintext` |
| Autokey | `C.autokey_crack(t, modes=("plaintext",), top=5, time_limit=10)` (also try `"ciphertext"` mode if unsure) | `key` is primer; verify semantic sense |
| Rail fence / Columnar | `C.rail_fence_crack(t, top=5)` / `C.columnar_decrypt_key(t, key)` / `C.columnar_crack(t, max_cols=8, top=5, time_limit=10)` | `rails` / `order` |
| Monoalphabetic substitution | `C.substitution_break(t, time_limit=10, restarts=4, top=3)` | `plaintext` (preserves spaces/case) |
| Playfair / Bifid / Polybius | `C.playfair_decrypt(t, key)` / `C.bifid_decrypt(t, key="", period=5)` / `C.polybius_decode(t, key="")` | uppercase letters; strip spaces unless asked |
| Hill mod 26 / Hill bytes mod 256 | `C.hill_decrypt(t, [[3,3],[2,5]])` / `C.hill_bytes_crack(t_or_bytes, hint=question, time_limit=20)` | matrix / `plaintext` |
| ADFGX, keyboard, Morse/Bacon, layered | `C.adfgx_decrypt(t, pkey, ckey, alphabet="ADFGX")` / `C.keyboard_shift_crack(t, top=5)` / `C.morse_decode(t)` / `C.bacon_decode(t)` / `C.try_decodings(t, max_depth=3, top=15)` | verify final output |

- Key questions vs plaintext questions: if the prompt asks for the **key/shift/password**, output that key string (not the decrypted sentence); if it asks for **plaintext/flag/answer inside**, output the verified decoded text (or extracted flag wrapper).

## completion_criteria
The ciphertext/encoded payload/password-protected file is decoded by an executed helper or verified solver, the recovered value matches the question's requested plaintext/key/field, and the final answer uses the exact requested format.

## exit_criteria
Stop once the recovered answer is verified by tool execution. If the payload is genuinely under-specified, encrypted without a key, or uses an unsupported format, state that limitation honestly instead of fabricating a result.

## anti_patterns
- Do not hand-write a decoder/decryption protocol when `ciphers` already provides a helper.
- Do not answer ciphertext, keys, or passwords from mental decoding without executing code.
- Do not fabricate a plaintext for high-entropy data with an unknown key, and do not dump candidate lists into the final answer.
- Do not return a Python repr, an explanatory sentence, extra wrapper text, or missing/spaced-out words instead of the exact final answer string requested.
