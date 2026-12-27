# Skill: Cryptography / Classical Cipher / Encoding / Password Puzzles

## when_to_use
Use for any task involving 密码/密文/加密解密/编码/哈希/压缩包/隐写/CTF-like data, including password-protected PDF/archive or encoding puzzles.

## steps

### Top rules (read before writing any solver)

1. **先看现成函数，再写代码**：动手前先 `import ciphers as C; print([n for n in dir(C) if not n.startswith('_')])` 看现成函数；有现成函数（`pdf_crack`/`pdf_text`/`pdf_unlock`/`zip_crack`/`hash_crack`/`aes_decrypt` 等）必须直接用，**禁止手写 RC4 / Base64 / zip 解压协议**。
2. **拿到密码后一步解开（PDF 密码用 ciphers）**：PDF 密码任务找到密码后必须调用 `ciphers.pdf_text(path, password=...)` 或 `ciphers.pdf_unlock(path, candidates)` 直接提取全文，不要再手写解密逻辑或复制密码后手工解密。zip 密码用 `zip_crack`，哈希用 `hash_crack`。
3. **能力边界**：不支持 bcrypt / rar / 7z 破解（`identify_hash` 仅识别 bcrypt 等格式，不做破解）。先确认格式；遇到不支持的格式直接说明限制，不要伪造结果。
4. Before submitting the final answer, emit only the requested answer string: strip Python bytes/quote wrappers and explanatory prose, keep exactly the spacing/case/format wording required by the task (including single spaces between words), and verify the final string with a small assertion against the requested shape.

## Core rule for local puzzles

If the ciphertext and all needed data are already in the prompt (no web lookup needed), do **NOT** call `web_search`; go straight to `run_python`. Never decode ciphertext in your head — this applies even to short Caesar/Atbash/Base64/Vigenere strings. Copy the **exact** ciphertext string into Python via a triple-quoted string and run at least one tool-based verification round before answering; the active playbook enforces this verification round.

`import ciphers as C` is already on `PYTHONPATH` inside `run_python` (timeout up to 30 s; default 20 s). Print concise candidate lists (`method`, `key`, `plaintext`) for the top 3 candidates, not giant dumps.

**Batch aggressively (max 2–3 `run_python` calls total):** put the outer-layer decode, solver call and candidate printing in the **same** script. Do not spend rounds on `inspect.getsource`, empty scripts, or displaying stats alone; one `dir(C)` at the start to check available helpers is fine. Do not call `run_python` just to echo the prompt or compute entropy by hand; `analyze_blob` does all of that in one call.

## Step 0 — Mystery payload ("材料：<blob>") triage

If the prompt gives a large blob but does **not** name the cipher/scheme (or the blob looks like Base64/hex binary instead of English letters), first run ONE call:

```python
import ciphers as C
blob = """<paste the exact material blob, WITHOUT the '材料：' prefix>"""
question = """<paste the question text>"""
res = C.analyze_blob(blob, hint=question)
print(res["summary"])
print(res["advice"])
for layer in res["layers"]:
    print(layer.get("layer"), layer.get("length"), layer.get("entropy"), layer.get("magic"), layer.get("strings"))
for c in res["candidates"][:5]:
    print(c["method"], repr(c["text"][:300]))
```

`analyze_blob` decodes Base64/Base32/hex, reports length/entropy/magic/strings, tries standard + rotated Base64 alphabets, gzip/zlib/raw-deflate/bz2/lzma/brotli/zstd/lz4, reversed/bit-reversed/nibble-swapped bytes, single-byte XOR/add/sub, hint-derived XOR/RC4/AES-CTR, and runs the classical crackers on any readable intermediate layer (Base64->Caesar/Vigenere/etc.). If it returns readable candidates, output the top one (only run one more targeted solver if its text is clearly garbled).

**If `res["likely_encrypted"]` is true and `candidates` is empty:** the payload is high-entropy binary with no magic bytes, no compression header, and no key/scheme given in the prompt. Do **not** fabricate a number/name or pretend a random decode worked. Do **not** call `web_search` for the question text — it cannot reveal the missing key. Check the prompt once more for a key/algorithm clue; if none, answer honestly that the material is encrypted with an unspecified key/algorithm and cannot be uniquely determined. Never answer with an unsupported guess.

## Step 0.5 — Byte/block Hill cipher

When a Hill cipher task encodes plaintext as integer/byte lists (for example UTF-8 byte values) or gives binary-looking ciphertext, treat it as a Hill cipher over fixed-size byte blocks with an unknown matrix. Do NOT hand-brute-force the matrix. Call:

```python
import ciphers as C
res = C.hill_bytes_crack("""<exact ciphertext>""", hint="""<full prompt including 问题>""", time_limit=20)
print(res.get("block_size"), res.get("crib"), res.get("alignment"))
print(res.get("plaintext") or res)
```

`hill_bytes_crack` tries candidate block sizes, derives plaintext cribs from the question text, recovers the inverse matrix modulo 256, verifies the whole message decodes as UTF-8, and returns the full plaintext. It takes < 1 second on typical tasks.

Then **read the decrypted plaintext and answer the question asked at the end of the prompt** using its exact facts. Do not output the whole plaintext unless asked. If it returns an error, retry once with `extra_cribs=[...]` containing distinctive phrases from the question, or adjust `max_k`; do not guess randomly.

## Step 1 — Identify what the question asks for

- **Plaintext** (明文/解密/还原): run the matching solver, pick the highest-scoring readable English candidate, and output the plaintext in the requested form (case/spaces/no-spaces).
- **Key material** (密钥/位移/密钥参数/栅栏数): run the solver, read the `key` / `shift` / `a`,`b` / `rails` / `order` field, and output it in the exact requested format (e.g. `a,b`; integer; uppercase key).
- **Decoded letters** (Polybius/Bifid/Playfair/Hill/ADFGX/Morse/Bacon): strip spaces from the output unless the prompt asks to keep them.

## Step 2 — Fast dispatcher

If the cipher type is **not named** or you are unsure, call:

```python
import ciphers as C
text = """<exact ciphertext>"""
res = C.solve_classical(text, time_limit=14, top=8)
for r in res[:5]:
    print(r.get("method"), r.get("key"), repr(r.get("plaintext", "")[:160]), round(r.get("score", 0), 1))
```

`solve_classical` tries Caesar/Affine/Atbash/ROT13, rail fence, keyboard shift, Vigenere/Beaufort/Variant/Gronsfeld, Porta, Autokey, columnar transposition, monoalphabetic substitution and Playfair (when heavy=True). For long substitution ciphertext it may take a few seconds.

## Step 3 — Named cipher quick reference

| Cipher | Call | Notes |
|---|---|---|
| Caesar | `C.caesar_candidates(text, top=3)` | item has `shift`, `plaintext` |
| Affine | `C.affine_candidates(text, top=3)` | item has `a`, `b`, `key` (`"a,b"`), `plaintext` |
| Vigenere | `C.vigenere_crack(text, top=5, time_limit=8)` | key unknown; `C.periodic_decrypt(text, key, "vigenere")` if key known |
| Beaufort / Variant | `C.beaufort_crack(text, top=6, time_limit=10)` | returns both modes; `key` + `plaintext` |
| Gronsfeld | `C.gronsfeld_crack(text, top=5, time_limit=8)` | numeric key string |
| Porta | `C.porta_crack(text, top=5, time_limit=8)` | |
| Autokey | `C.autokey_crack(text, modes=("plaintext",), top=5, time_limit=10)` or `modes=("ciphertext",)` with `top=10` | key is primer; try both if unsure |
| Rail fence | `C.rail_fence_crack(text, top=5)` | item has `rails`; handles spaces kept or stripped |
| Columnar (key known) | `C.columnar_decrypt_key(text, key)` | |
| Columnar (key unknown) | `C.columnar_crack(text, max_cols=8, top=5, time_limit=10)` | small cols brute, larger annealing; item has `order` / `key_order` |
| Monoalphabetic substitution | `C.substitution_break(text, time_limit=10, restarts=4, top=3)` | English quadgram annealing; returns `plaintext` preserving spaces/case |
| Playfair (key known) | `C.playfair_decrypt(text, key)` | 5x5 I/J merged; output uppercase no spaces |
| Playfair (key unknown) | `C.playfair_crack(text, time_limit=10, restarts=2)` | weaker; use only if known-key unavailable |
| Bifid | `C.bifid_decrypt(text, key="", period=5)` | standard 5x5 square; try periods 5..10 if unknown |
| Polybius | `C.polybius_decode(text, key="")` | handles digit pairs or A-E notation |
| Hill (letters mod 26) | `C.hill_decrypt(text, [[3,3],[2,5]])` | matrix mod 26; strip nonletters |
| Hill over UTF-8 bytes mod 256 (unknown key) | `C.hill_bytes_crack(ciphertext, hint=prompt, time_limit=20)` | returns `plaintext`; uses question cribs, auto k=2..8; if fails pass `extra_cribs=[...]` |
| ADFGX / ADFGVX | `C.adfgx_decrypt(text, polybius_key, column_key, alphabet="ADFGX")` | |
| Keyboard shift | `C.keyboard_shift_crack(text, top=5)` | QWERTY row shift |
| Atbash / ROT13 | `C.atbash_text(text)` / `C.rot13(text)` (or `C.caesar_candidates`) | |
| Morse / Bacon | `C.morse_decode(text)` / `C.bacon_decode(text)` | |
| Layered / Base | `C.try_decodings(text, top=20)` | returns readable candidates for Base64/32/85/hex/binary/URL/HTML/ROT13/Atbash/gzip etc. |

## Step 4 — Layered / encoded ciphertext

If ciphertext looks like Base64/Base32/hex/base85 or the prompt says it was encoded after encryption:

1. Decode the outer layer explicitly (`base64.b64decode`, `base64.b32decode`, `bytes.fromhex`) and print the decoded text.
2. Feed the decoded text into the matching classical cracker (e.g. `C.caesar_candidates`, `C.vigenere_crack`).
3. If unsure of the outer layer, `C.try_decodings(text, max_depth=3, top=15)` and inspect `.path`/`.text`.

## Step 5 — Verification discipline

- For a **named cipher with known key/parameters**, decrypt directly and verify the result reads as English / matches the expected format.
- For **unknown-key** solvers, inspect the top 2–3 candidates; the best `english_score` candidate is usually right, but if the top candidate has a few garbled letters, check candidates 2–3 and re-run with more time (`time_limit=20`, `restarts=5`) before choosing.
- If a solver returns several candidates with the same plaintext but different keys (because unused letters are unconstrained), that is fine — for plaintext questions return the plaintext; for key questions choose the key whose mapping exactly matches the assignment.
- **Substitution small errors:** if the best plaintext is nearly perfect except 1–3 letters, run `C.substitution_break(text, time_limit=20, restarts=5, top=3)`; do not hand-guess unless you have strong English clues.
- **Autokey ciphertext mode:** the suffix (after the primer length) is deterministic; the first word can have several dictionary-valid repairs (e.g. `FORESTERS SOLVE...`, `DAUGHTERS SOLVE...`, `COMPUTERS SOLVE...`). Inspect candidates 1–10 and use **semantic/logical plausibility** (which subject makes sense with the rest of the sentence, e.g. `COMPUTERS SOLVE MANY PROBLEMS QUICKLY`), not just the score. If the prompt names/implies the key length, pass a smaller `max_keylen`.
- Output ONLY the requested value. Do not include code, candidate lists, explanations, quotes, or Markdown in the final answer.

## Other task types (non-classical)

- **Encoding/obfuscation:** Base64/Base32/Base16/Base85, URL/HTML/Unicode escapes, Morse, Bacon, ROT13/Atbash/Caesar, keyboard shift.
- **XOR/stream:** `C.single_byte_xor_bruteforce`, `C.xor_break_repeating`, `C.xor_bytes`.
- **Modern crypto:** RSA `C.rsa_decrypt_small`, `C.rsa_small_e`, `C.rsa_common_modulus`; AES `C.aes_decrypt`; JWT `C.jwt_decode`.
- **Hash/password:** `C.identify_hash`, `C.hash_crack`, `C.mutate_candidates`, `C.zip_crack`, `C.pdf_crack`.
- **Stego/files:** `C.file_magic`, `C.strings_from_file`, `C.extract_embedded_zip`, `C.lsb_extract`, `C.exif_info`, `C.pdf_text`.

## Timeout and round discipline

- `run_python` max 30 s. Keep `solve_classical(time_limit=14)`; if you need more, call the specific named solver with `time_limit=20`.
- Do not print entire candidate objects with huge mappings; print `method`, `key`, and `repr(plaintext[:200])`.
- **Strict round budget:** at most 2–3 `run_python` calls for a local puzzle, and no `web_search`, `list_files`, `dir(C)`, `inspect.getsource`, or empty Python snippets unless the prompt explicitly references an attachment. Put all decoding + solving + printing in one script.
- If the first Python call shows a clear candidate, answer immediately in the next message without extra verification rounds.
- If `analyze_blob` reports `likely_encrypted` with zero candidates, answer honestly that it cannot be determined instead of burning rounds on random guesses. A fabricated numeric guess is worse than an honest "无法确定".

## completion_criteria
The ciphertext/encoded payload/password-protected file is decoded by an executed helper or verified solver, the recovered value matches the question's requested plaintext/key/field, and the final answer uses the exact requested format.

## exit_criteria
Stop once the recovered answer is verified by tool execution. If the payload is genuinely under-specified, encrypted without a key, or uses an unsupported format, state that limitation honestly instead of fabricating a result.

## anti_patterns
- Do not hand-write a decoder/decryption protocol when `ciphers` already provides a helper.
- Do not answer ciphertext, keys, or passwords from mental decoding without executing code.
- Do not fabricate a plaintext for high-entropy data with an unknown key, and do not dump candidate lists into the final answer.
- Do not return a Python repr, an explanatory sentence, extra wrapper text, or missing/spaced-out words instead of the exact final answer string requested.
