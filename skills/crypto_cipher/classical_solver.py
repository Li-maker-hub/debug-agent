"""Classical cipher solvers and English scoring helpers.

Loaded via `import ciphers as C` (all public functions are re-exported by
ciphers.py). Pure standard library; optional numpy not required.
"""
from __future__ import annotations

import bz2
import hashlib
import lzma
import math
import random
import re
import string
import time
import zlib
from typing import Any, Dict, List, Optional, Sequence, Tuple

A = string.ascii_uppercase
_IDX = {c: i for i, c in enumerate(A)}
_WORD: Dict[str, int] = {}
_QUAD: Dict[str, int] = {}
_TRI: Dict[str, int] = {}
# Unseen n-grams should score slightly worse than the rarest observed ones.
_QUAD_FLOOR = -4400
_TRI_FLOOR = -3700
_NGRAMS_LOADED = False


def _ensure_ngrams() -> None:
    """Decompress and index the n-gram archive on first actual use."""
    global _NGRAMS_LOADED, _WORD, _QUAD, _TRI, _QUAD_FLOOR, _TRI_FLOOR
    if _NGRAMS_LOADED:
        return
    try:
        from .ngrams import load_ngram_data
    except Exception:  # pragma: no cover
        from ngrams import load_ngram_data
    quad_data, tri_data, word_data = load_ngram_data()
    word: Dict[str, int] = {}
    for line in word_data.splitlines():
        parts = line.split()
        if len(parts) == 2:
            word[parts[0]] = int(parts[1])
    quad: Dict[str, int] = {}
    for line in quad_data.splitlines():
        parts = line.split()
        if len(parts) == 2:
            quad[parts[0]] = int(parts[1])
    tri: Dict[str, int] = {}
    for line in tri_data.splitlines():
        parts = line.split()
        if len(parts) == 2:
            tri[parts[0]] = int(parts[1])
    _WORD = word
    _QUAD = quad
    _TRI = tri
    _QUAD_FLOOR = (min(quad.values()) - 40) if quad else -4400
    _TRI_FLOOR = (min(tri.values()) - 40) if tri else -3700
    _NGRAMS_LOADED = True


def _letters_only(text: str) -> str:
    return "".join(c for c in str(text).upper() if "A" <= c <= "Z")


def english_score(text: str) -> float:
    """Composite English-likeness score (higher = more English-like).

    Quadgram average log-probability (scaled) + smaller trigram/word bonuses.
    Works with or without spaces; ideal for comparing fixed-length candidates.
    """
    _ensure_ngrams()
    s = str(text)
    letters = _letters_only(s).lower()
    n = len(letters)
    if n == 0:
        return -1e9
    if n >= 4:
        q = 0
        get = _QUAD.get
        for i in range(n - 3):
            q += get(letters[i:i + 4], _QUAD_FLOOR)
        qavg = q / (n - 3)
    else:
        qavg = -3300.0
    if n >= 3:
        t = 0
        gett = _TRI.get
        for i in range(n - 2):
            t += gett(letters[i:i + 3], _TRI_FLOOR)
        tavg = t / (n - 2)
    else:
        tavg = -3000.0
    score = qavg + 0.15 * (tavg - qavg)
    # Word-frequency bonus when whitespace/punctuation gives word boundaries.
    # _WORD values are negative log-frequency scores (more common = less negative).
    words = re.findall(r"[A-Za-z]+", s.lower())
    if len(words) >= 2:
        z = 0
        known = 0
        UNKNOWN_W = -8000.0
        for w in words:
            v = _WORD.get(w)
            if v is not None:
                z += v
                known += 1
            else:
                z += UNKNOWN_W
        score += 0.05 * (z / len(words)) + 2.0 * (known / len(words))
        # Penalise single-letter non-a/i words.
        bad_single = sum(1 for w in words if len(w) == 1 and w not in ("a", "i"))
        score -= 4.0 * bad_single / len(words)
    return score


def quick_score(text: str) -> float:
    """Faster quadgram-only score for annealing inner loops."""
    _ensure_ngrams()
    letters = _letters_only(text).lower()
    n = len(letters)
    if n < 4:
        return -3300.0
    q = 0
    get = _QUAD.get
    for i in range(n - 3):
        q += get(letters[i:i + 4], _QUAD_FLOOR)
    return q / (n - 3)


def _match_pattern(word: str, pat: str) -> bool:
    if len(word) != len(pat):
        return False
    for a, b in zip(word, pat):
        if b != "?" and a != b:
            return False
    return True


_PATTERN_CACHE: Dict[str, List[str]] = {}
_WORDS_BY_LEN: Optional[Dict[int, List[str]]] = None


def _word_pattern_candidates(pat: str, limit: int = 24) -> List[str]:
    """Dictionary words matching a lowercase pattern where '?' is a wildcard."""
    _ensure_ngrams()
    global _WORDS_BY_LEN
    if pat in _PATTERN_CACHE:
        return _PATTERN_CACHE[pat]
    if _WORDS_BY_LEN is None:
        by_len: Dict[int, List[str]] = {}
        for w in _WORD:
            if w.isalpha():
                by_len.setdefault(len(w), []).append(w)
        for ln in by_len:
            # Most frequent words first (values are negative; larger = more common).
            by_len[ln].sort(key=lambda w: _WORD.get(w, -99999), reverse=True)
        _WORDS_BY_LEN = by_len
    pool = _WORDS_BY_LEN.get(len(pat), [])
    out = [w for w in pool if _match_pattern(w, pat)][:limit]
    _PATTERN_CACHE[pat] = out
    return out


def _repair_prefix_words_variants(text: str, unknown_upto: int, limit: int = 8) -> List[str]:
    """Return plausible word-dictionary repairs for corrupted leading letters."""
    _ensure_ngrams()
    tokens = re.findall(r"[A-Za-z]+|[^A-Za-z]+", str(text))
    patterns: List[Optional[str]] = []
    letter_idx = 0
    for tok in tokens:
        if tok.isalpha():
            chars = []
            for ch in tok:
                chars.append("?" if letter_idx < unknown_upto else ch.lower())
                letter_idx += 1
            patterns.append("".join(chars))
        else:
            patterns.append(None)
    aff = [i for i, p in enumerate(patterns) if p and "?" in p]
    if not aff:
        return [text]
    cands: Dict[int, List[str]] = {}
    for i in aff:
        cs = _word_pattern_candidates(patterns[i], limit=40)
        if not cs:
            return [text]
        cands[i] = cs
    # Beam over affected words using dictionary log-frequency, then rerank by english_score.
    beam: List[tuple] = [([], 0.0)]  # ([(token_idx, word)], word_log_sum)
    for i in aff:
        nxt = []
        for picks, sc in beam:
            for w in cands[i]:
                nxt.append((picks + [(i, w)], sc + _WORD.get(w, -8000)))
        nxt.sort(key=lambda x: x[1], reverse=True)
        beam = nxt[:60]
    scored: List[tuple] = []
    freq_order: List[str] = []
    seen_text = set()
    for picks, _ws in beam:
        filled = []
        pmap = {i: w for i, w in picks}
        for i, tok in enumerate(tokens):
            if patterns[i] is None:
                filled.append(tok)
            elif i in pmap:
                w = pmap[i]
                out = []
                for j, orig_ch in enumerate(tok):
                    ch = w[j]
                    out.append(ch.upper() if orig_ch.isupper() else ch.lower())
                filled.append("".join(out))
            else:
                filled.append(tok)
        cand_text = "".join(filled)
        norm = re.sub(r"\s+", " ", cand_text).strip().lower()
        if norm in seen_text:
            continue
        seen_text.add(norm)
        scored.append((english_score(cand_text), cand_text))
        freq_order.append(cand_text)
    scored.sort(key=lambda x: x[0], reverse=True)
    # Cover both word-frequency order (modern vocab) and ngram-score order so
    # semantically ambiguous prefixes (e.g. COMPUTERS vs FORESTERS ... SOLVE)
    # all reach the caller for final disambiguation.
    picked: List[str] = []
    half = max(1, int(limit) // 2)
    for t in [x[1] for x in scored[:half]] + freq_order[:max(1, int(limit) - half)]:
        if t not in picked:
            picked.append(t)
    return picked[:max(1, int(limit))]


def _repair_prefix_words(text: str, unknown_upto: int) -> str:
    return _repair_prefix_words_variants(text, unknown_upto, limit=1)[0]


def _case_like(orig: str, plain: str) -> str:
    """Apply letter case pattern of orig onto plain (same letters positions)."""
    out = []
    j = 0
    for ch in orig:
        if ch.isalpha() and j < len(plain):
            p = plain[j]
            out.append(p.upper() if ch.isupper() else p.lower())
            j += 1
        else:
            out.append(ch)
    if j < len(plain):
        out.append(plain[j:])
    return "".join(out)


# ---------------------------------------------------------------------------
# Caesar / affine / atbash / keyboard
# ---------------------------------------------------------------------------
def _shift_text(text: str, shift: int) -> str:
    out = []
    for ch in text:
        if "A" <= ch <= "Z":
            out.append(chr((ord(ch) - 65 + shift) % 26 + 65))
        elif "a" <= ch <= "z":
            out.append(chr((ord(ch) - 97 + shift) % 26 + 97))
        else:
            out.append(ch)
    return "".join(out)


def caesar_candidates(text: str, top: int = 10) -> List[Dict[str, Any]]:
    res = []
    for shift in range(26):
        dec = _shift_text(text, -shift)
        res.append({"method": "caesar", "shift": shift, "key": str(shift), "plaintext": dec, "text": dec, "score": english_score(dec)})
    res.sort(key=lambda x: x["score"], reverse=True)
    return res[:top]


def affine_decrypt_text(text: str, a: int, b: int) -> str:
    a %= 26; b %= 26
    if math.gcd(a, 26) != 1:
        return text
    ai = pow(a, -1, 26)
    out = []
    for ch in text:
        if "A" <= ch <= "Z":
            out.append(chr((ai * (ord(ch) - 65 - b)) % 26 + 65))
        elif "a" <= ch <= "z":
            out.append(chr((ai * (ord(ch) - 97 - b)) % 26 + 97))
        else:
            out.append(ch)
    return "".join(out)


def affine_candidates(text: str, top: int = 10) -> List[Dict[str, Any]]:
    res = []
    for a in range(1, 26):
        if math.gcd(a, 26) != 1:
            continue
        for b in range(26):
            dec = affine_decrypt_text(text, a, b)
            res.append({"method": "affine", "a": a, "b": b, "key": f"{a},{b}", "plaintext": dec, "text": dec, "score": english_score(dec)})
    res.sort(key=lambda x: x["score"], reverse=True)
    return res[:top]


def atbash_text(text: str) -> str:
    out = []
    for ch in text:
        if "A" <= ch <= "Z":
            out.append(chr(90 - (ord(ch) - 65)))
        elif "a" <= ch <= "z":
            out.append(chr(122 - (ord(ch) - 97)))
        else:
            out.append(ch)
    return "".join(out)


# ---------------------------------------------------------------------------
# Periodic polyalphabetic ciphers: Vigenere / Beaufort / Variant / Gronsfeld
# ---------------------------------------------------------------------------
def _periodic_decrypt_letters(cvals: List[int], key: Sequence[int], mode: str) -> List[int]:
    out = []
    kl = len(key)
    for i, c in enumerate(cvals):
        k = key[i % kl]
        if mode == "vigenere":
            out.append((c - k) % 26)
        elif mode == "beaufort":
            out.append((k - c) % 26)
        elif mode == "variant":
            out.append((c + k) % 26)
        elif mode == "gronsfeld":
            out.append((c - k) % 26)
        else:
            out.append((c - k) % 26)
    return out


def _ints_to_text_like(orig: str, vals: Sequence[int]) -> str:
    out = []
    j = 0
    for ch in orig:
        if ch.isascii() and ch.isalpha():
            p = A[vals[j] % 26]
            out.append(p if ch.isupper() else p.lower())
            j += 1
        else:
            out.append(ch)
    return "".join(out)


def periodic_decrypt(text: str, key: str, mode: str = "vigenere") -> str:
    if mode in ("gronsfeld",):
        kv = [int(c) for c in re.sub(r"[^0-9]", "", str(key))]
        if not kv:
            return text
    else:
        kv = [_IDX[c] for c in str(key).upper() if c in _IDX]
        if not kv:
            return text
    cvals = [_IDX[c] for c in _letters_only(text)]
    p = _periodic_decrypt_letters(cvals, kv, mode)
    return _ints_to_text_like(text, p)


def _minimal_period(seq: Sequence[int]) -> List[int]:
    n = len(seq)
    for L in range(1, n + 1):
        if n % L == 0 and all(seq[i] == seq[i % L] for i in range(n)):
            return list(seq[:L])
    return list(seq)


def periodic_break(
    text: str,
    modes: Sequence[str] = ("vigenere", "beaufort", "variant"),
    max_keylen: int = 16,
    top: int = 6,
    time_limit: float = 8.0,
    min_keylen: int = 2,
) -> List[Dict[str, Any]]:
    """Break periodic substitution ciphers with per-column frequency init + hill climb."""
    t0 = time.time()
    orig_text = str(text)
    cvals = [_IDX[c] for c in _letters_only(orig_text)]
    n = len(cvals)
    if n < 8:
        return []
    maxL = max(1, min(int(max_keylen), max(1, n // 4)))
    candidates: List[Dict[str, Any]] = []
    seen_texts = set()
    rng = random.Random(20261224)

    def avg_ic(L: int) -> float:
        total = 0.0
        for pos in range(L):
            col = cvals[pos::L]
            if len(col) < 2:
                continue
            cnt: Dict[int, int] = {}
            for c in col:
                cnt[c] = cnt.get(c, 0) + 1
            m = len(col)
            total += sum(v * (v - 1) for v in cnt.values()) / (m * (m - 1))
        return total / L

    # True key length (and its multiples) maximize per-column index of
    # coincidence; keep the best candidates and a few small lengths.
    ics = [(avg_ic(L), L) for L in range(max(1, min_keylen), maxL + 1)]
    ics.sort(reverse=True)
    length_set = {L for _, L in ics[:5]}
    length_set.update(range(max(1, min_keylen), min(8, maxL) + 1))
    lengths = sorted(length_set)

    for mode in modes:
        for L in lengths:
            if time.time() - t0 > time_limit:
                break
            maxv = 9 if mode == "gronsfeld" else 25

            def full_score(kv: Sequence[int]) -> float:
                pv = _periodic_decrypt_letters(cvals, kv, mode)
                return quick_score("".join(A[x] for x in pv))

            # Initial key via per-column unigram frequency best shift.
            init_key = []
            for pos in range(L):
                col = cvals[pos::L]
                if not col:
                    init_key.append(0); continue
                best_k, best_sc = 0, -1e18
                for k in range(maxv + 1):
                    sc = 0.0
                    for c in col:
                        if mode in ("vigenere", "gronsfeld"):
                            p = (c - k) % 26
                        elif mode == "beaufort":
                            p = (k - c) % 26
                        else:
                            p = (c + k) % 26
                        sc += _ENGLISH_LOG[p]
                    if sc > best_sc:
                        best_sc, best_k = sc, k
                init_key.append(best_k)

            def descend(start_key: Sequence[int]) -> Tuple[float, List[int]]:
                key = list(start_key)
                cur = full_score(key)
                for _pass in range(3):
                    improved = False
                    for pos in range(L):
                        old = key[pos]
                        best_v, best_sc = old, cur
                        for v in range(maxv + 1):
                            if v == old:
                                continue
                            key[pos] = v
                            sc = full_score(key)
                            if sc > best_sc:
                                best_sc, best_v = sc, v
                        key[pos] = best_v
                        if best_sc > cur + 1e-9:
                            cur = best_sc
                            improved = True
                        else:
                            key[pos] = old
                    if not improved:
                        break
                return cur, key

            starts: List[List[int]] = [init_key, [0] * L]
            for _ in range(3):
                starts.append([rng.randint(0, maxv) for _ in range(L)])
            best_cur, best_key = -1e18, list(init_key)
            for st in starts:
                sc, kk = descend(st)
                if sc > best_cur:
                    best_cur, best_key = sc, kk
            # Short simulated annealing burst to escape local optima.
            key = list(best_key)
            cur = best_cur
            temp = 8.0
            for _it in range(1600):
                if time.time() - t0 > time_limit:
                    break
                pos = rng.randrange(L)
                old = key[pos]
                nv = rng.randint(0, maxv)
                if nv == old:
                    continue
                key[pos] = nv
                sc = full_score(key)
                if sc >= cur or rng.random() < math.exp((sc - cur) / max(1e-6, temp)):
                    cur = sc
                    if sc > best_cur:
                        best_cur, best_key = sc, list(key)
                else:
                    key[pos] = old
                temp *= 0.998
                if temp < 0.5:
                    temp = 0.5
            sc2, key2 = descend(best_key)
            if sc2 > best_cur:
                best_cur, best_key = sc2, key2

            key = _minimal_period(best_key)
            dec = _ints_to_text_like(orig_text, _periodic_decrypt_letters(cvals, key, mode))
            canon = re.sub(r"\s+", " ", dec.strip().lower())
            if canon in seen_texts:
                continue
            seen_texts.add(canon)
            kstr = "".join(str(x) for x in key) if mode == "gronsfeld" else "".join(A[x] for x in key)
            candidates.append({
                "method": mode if mode != "gronsfeld" else "gronsfeld",
                "key": kstr, "key_len": len(key), "plaintext": dec, "text": dec,
                "score": english_score(dec), "qscore": best_cur,
            })
    candidates.sort(key=lambda x: x["score"], reverse=True)
    return candidates[:top]


# English unigram log frequencies for initial keys.
_ENGLISH_FREQ = [0.08167, 0.01492, 0.02782, 0.04253, 0.12702, 0.02228, 0.02015,
                 0.06094, 0.06966, 0.00153, 0.00772, 0.04025, 0.02406, 0.06749,
                 0.07507, 0.01929, 0.00095, 0.05987, 0.06327, 0.09056, 0.02758,
                 0.00978, 0.02360, 0.00150, 0.01974, 0.00074]
_ENGLISH_LOG = [math.log(max(1e-5, x)) for x in _ENGLISH_FREQ]


def vigenere_crack(text: str, max_keylen: int = 16, top: int = 5, time_limit: float = 8.0) -> List[Dict[str, Any]]:
    return periodic_break(text, modes=("vigenere",), max_keylen=max_keylen, top=top, time_limit=time_limit)


def beaufort_crack(text: str, max_keylen: int = 16, top: int = 5, time_limit: float = 8.0) -> List[Dict[str, Any]]:
    return periodic_break(text, modes=("beaufort", "variant"), max_keylen=max_keylen, top=top, time_limit=time_limit)


def gronsfeld_crack(text: str, max_keylen: int = 12, top: int = 5, time_limit: float = 6.0) -> List[Dict[str, Any]]:
    return periodic_break(text, modes=("gronsfeld",), max_keylen=max_keylen, top=top, time_limit=time_limit)


def porta_decrypt(text: str, key: str) -> str:
    """Porta cipher (reciprocal tableau, pairs of letters share a row)."""
    kv = [_IDX[c] for c in str(key).upper() if c in _IDX]
    if not kv:
        return text
    out = []
    j = 0
    for ch in text:
        if ch.isascii() and ch.isalpha():
            c = _IDX[ch.upper()]
            k = kv[j % len(kv)] // 2  # 0..12
            # Porta is reciprocal: encryption == decryption.
            if k == 0:
                p = (c + 13) % 26
            else:
                # Table: first half A-M maps to second half N-Z shifted.
                if c < 13:
                    p = 13 + ((c + k) % 13)
                else:
                    p = (c - 13 - k) % 13
            out.append(A[p] if ch.isupper() else A[p].lower())
            j += 1
        else:
            out.append(ch)
    return "".join(out)


def porta_crack(text: str, max_keylen: int = 10, top: int = 5, time_limit: float = 6.0) -> List[Dict[str, Any]]:
    t0 = time.time()
    orig = str(text)
    cvals = [_IDX[c] for c in _letters_only(orig)]
    n = len(cvals)
    if n < 10:
        return []
    maxL = min(int(max_keylen), max(1, n // 4))
    rng = random.Random(4242)

    def avg_ic(L: int) -> float:
        tot = 0.0
        for pos in range(L):
            col = cvals[pos::L]
            if len(col) < 2:
                continue
            cnt: Dict[int, int] = {}
            for c in col:
                cnt[c] = cnt.get(c, 0) + 1
            m = len(col)
            tot += sum(v * (v - 1) for v in cnt.values()) / (m * (m - 1))
        return tot / L

    ics = sorted(((avg_ic(L), L) for L in range(1, maxL + 1)), reverse=True)
    lengths = {L for _, L in ics[:5]}
    lengths.update(range(1, min(6, maxL) + 1))

    def dec_vals(kv):
        klen = len(kv)
        out = []
        for i, c in enumerate(cvals):
            k = kv[i % klen] // 2
            if k == 0:
                out.append((c + 13) % 26)
            elif c < 13:
                out.append(13 + ((c + k) % 13))
            else:
                out.append((c - 13 - k) % 13)
        return out

    cands = []
    seen = set()
    for L in sorted(lengths):
        if time.time() - t0 > time_limit:
            break

        def fsc(kv):
            return quick_score("".join(A[x] for x in dec_vals(kv)))

        def descend(start):
            kv = list(start)
            cur = fsc(kv)
            for _pass in range(3):
                improved = False
                for pos in range(L):
                    old = kv[pos]
                    best_v, best_sc = old, cur
                    for v in range(26):
                        if v == old:
                            continue
                        kv[pos] = v
                        sc = fsc(kv)
                        if sc > best_sc:
                            best_sc, best_v = sc, v
                    kv[pos] = best_v
                    if best_sc > cur + 1e-9:
                        cur = best_sc; improved = True
                    else:
                        kv[pos] = old
                if not improved:
                    break
            return cur, kv

        starts = [[0] * L] + [[rng.randint(0, 25) for _ in range(L)] for _ in range(4)]
        best_sc, best_key = -1e18, [0] * L
        for st in starts:
            sc, kk = descend(st)
            if sc > best_sc:
                best_sc, best_key = sc, kk
        # SA burst on best key
        kv = list(best_key)
        cur = best_sc
        temp = 8.0
        for _it in range(1200):
            if time.time() - t0 > time_limit:
                break
            pos = rng.randrange(L)
            old = kv[pos]
            nv = rng.randint(0, 25)
            if nv == old:
                continue
            kv[pos] = nv
            sc = fsc(kv)
            if sc >= cur or rng.random() < math.exp((sc - cur) / max(1e-6, temp)):
                cur = sc
                if sc > best_sc:
                    best_sc, best_key = sc, list(kv)
            else:
                kv[pos] = old
            temp *= 0.997
            if temp < 0.5:
                temp = 0.5
        sc2, k2 = descend(best_key)
        if sc2 > best_sc:
            best_sc, best_key = sc2, k2
        best_key = _minimal_period(best_key)
        dec = _ints_to_text_like(orig, dec_vals(best_key))
        canon = re.sub(r"\s+", " ", dec.strip().lower())
        if canon in seen:
            continue
        seen.add(canon)
        cands.append({
            "method": "porta", "key": "".join(A[x] for x in best_key), "key_len": len(best_key),
            "plaintext": dec, "text": dec, "score": english_score(dec), "qscore": best_sc,
        })
    cands.sort(key=lambda x: x["score"], reverse=True)
    return cands[:top]


# ---------------------------------------------------------------------------
# Autokey cipher (plaintext autokey and ciphertext autokey)
# ---------------------------------------------------------------------------
def autokey_decrypt(text: str, primer: str, mode: str = "plaintext") -> str:
    kv = [_IDX[c] for c in str(primer).upper() if c in _IDX]
    if not kv:
        return text
    cvals = [_IDX[c] for c in _letters_only(text)]
    m = len(kv)
    pvals: List[int] = []
    for i, c in enumerate(cvals):
        if i < m:
            p = (c - kv[i]) % 26
        elif mode == "ciphertext":
            p = (c - cvals[i - m]) % 26
        else:
            p = (c - pvals[i - m]) % 26
        pvals.append(p)
    return _ints_to_text_like(text, pvals)


def autokey_crack(
    text: str,
    modes: Sequence[str] = ("plaintext", "ciphertext"),
    max_keylen: int = 12,
    top: int = 5,
    time_limit: float = 8.0,
) -> List[Dict[str, Any]]:
    t0 = time.time()
    orig = str(text)
    cvals = [_IDX[c] for c in _letters_only(orig)]
    n = len(cvals)
    if n < 16:
        return []
    maxL = max(1, min(int(max_keylen), max(1, n // 4)))
    cands: List[Dict[str, Any]] = []
    seen = set()
    rng = random.Random(987654)

    for mode in modes:
        for m in range(1, maxL + 1):
            if time.time() - t0 > time_limit:
                break

            def state_to_primer(state: Sequence[int]) -> List[int]:
                if mode == "ciphertext":
                    # state = first m plaintext letters; derive primer from C_i = P_i + K_i
                    return [(cvals[i] - state[i]) % 26 for i in range(m)]
                return list(state)

            def dec_vals_from_state(state: Sequence[int]) -> List[int]:
                kv = state_to_primer(state)
                pv: List[int] = []
                for i, c in enumerate(cvals):
                    if i < m:
                        p = (c - kv[i]) % 26
                    elif mode == "ciphertext":
                        p = (c - cvals[i - m]) % 26
                    else:
                        p = (c - pv[i - m]) % 26
                    pv.append(p)
                return pv

            def score_state(state: Sequence[int]) -> float:
                pv = dec_vals_from_state(state)
                return quick_score("".join(A[x] for x in pv))

            def descend(start):
                st = list(start)
                cur = score_state(st)
                for _pass in range(3):
                    improved = False
                    for pos in range(m):
                        old = st[pos]
                        best_v, best_sc = old, cur
                        for v in range(26):
                            if v == old:
                                continue
                            st[pos] = v
                            sc = score_state(st)
                            if sc > best_sc:
                                best_sc, best_v = sc, v
                        st[pos] = best_v
                        if best_sc > cur + 1e-9:
                            cur = best_sc; improved = True
                        else:
                            st[pos] = old
                    if not improved:
                        break
                return cur, st

            starts = [[0] * m, [4] * m]
            for _ in range(3):
                starts.append([rng.randint(0, 25) for _ in range(m)])
            best_sc, best_state = -1e18, [0] * m
            for stt in starts:
                sc, kk = descend(stt)
                if sc > best_sc:
                    best_sc, best_state = sc, kk
            # SA burst
            st = list(best_state)
            cur = best_sc
            temp = 10.0
            for _it in range(1400):
                if time.time() - t0 > time_limit:
                    break
                pos = rng.randrange(m)
                old = st[pos]
                nv = rng.randint(0, 25)
                if nv == old:
                    continue
                st[pos] = nv
                sc = score_state(st)
                if sc >= cur or rng.random() < math.exp((sc - cur) / max(1e-6, temp)):
                    cur = sc
                    if sc > best_sc:
                        best_sc, best_state = sc, list(st)
                else:
                    st[pos] = old
                temp *= 0.9965
                if temp < 0.5:
                    temp = 0.5
            sc2, st2 = descend(best_state)
            if sc2 > best_sc:
                best_sc, best_state = sc2, st2
            primer = state_to_primer(best_state)
            dec_text = _ints_to_text_like(orig, dec_vals_from_state(best_state))
            variants = [dec_text]
            if mode == "ciphertext":
                variants = _repair_prefix_words_variants(dec_text, m, limit=8)
            for vtext in variants:
                vprimer = primer
                if mode == "ciphertext" and vtext != dec_text:
                    pl = [_IDX[c] for c in _letters_only(vtext)[:m]]
                    if len(pl) == m:
                        vprimer = [(cvals[i] - pl[i]) % 26 for i in range(m)]
                canon = re.sub(r"\s+", " ", vtext.strip().lower())
                if canon in seen:
                    continue
                seen.add(canon)
                cands.append({
                    "method": f"autokey_{mode}", "key": "".join(A[x] for x in vprimer), "primer": "".join(A[x] for x in vprimer),
                    "key_len": len(vprimer), "plaintext": vtext, "text": vtext,
                    "score": english_score(vtext), "qscore": best_sc,
                })
    cands.sort(key=lambda x: x["score"], reverse=True)
    return cands[:top]


# ---------------------------------------------------------------------------
# Rail fence
# ---------------------------------------------------------------------------
def rail_fence_decrypt_text(text: str, rails: int) -> str:
    if rails <= 1:
        return text
    pattern = []
    r, step = 0, 1
    for _ in text:
        pattern.append(r)
        if r == 0:
            step = 1
        elif r == rails - 1:
            step = -1
        r += step
    counts = [pattern.count(i) for i in range(rails)]
    rows, idx = [], 0
    for c in counts:
        rows.append(list(text[idx:idx + c]))
        idx += c
    ptr = [0] * rails
    out = []
    for rr in pattern:
        out.append(rows[rr][ptr[rr]])
        ptr[rr] += 1
    return "".join(out)


def rail_fence_crack(text: str, max_rails: int = 12, top: int = 5) -> List[Dict[str, Any]]:
    res = []
    orig = str(text)
    for rails in range(2, max(3, min(int(max_rails), max(3, len(orig) // 2))) + 1):
        dec = rail_fence_decrypt_text(orig, rails)
        res.append({"method": "rail_fence", "rails": rails, "key": str(rails), "plaintext": dec, "text": dec, "score": english_score(dec)})
    # Also try stripping spaces (encrypt letters only).
    if re.search(r"\s", orig):
        stripped = re.sub(r"\s+", "", orig)
        for rails in range(2, max(3, min(int(max_rails), max(3, len(stripped) // 2))) + 1):
            dec = rail_fence_decrypt_text(stripped, rails)
            res.append({"method": "rail_fence_nospace", "rails": rails, "key": str(rails), "plaintext": dec, "text": dec, "score": english_score(dec)})
    res.sort(key=lambda x: x["score"], reverse=True)
    return res[:top]


# ---------------------------------------------------------------------------
# Columnar transposition
# ---------------------------------------------------------------------------
def columnar_decode_order(text: str, order: Sequence[int]) -> str:
    order = list(order)
    n = len(order)
    if n <= 1:
        return text
    L = len(text)
    rows = (L + n - 1) // n
    rem = L % n
    lengths = [rows if (rem == 0 or col < rem) else rows - 1 for col in range(n)]
    cols: Dict[int, str] = {}
    idx = 0
    for col in order:
        size = lengths[col] if 0 <= col < n else 0
        cols[col] = text[idx:idx + size]
        idx += size
    out = []
    for r in range(rows):
        for col in range(n):
            chunk = cols.get(col, "")
            if r < len(chunk):
                out.append(chunk[r])
    return "".join(out)


def columnar_encrypt_key(text: str, key: str) -> str:
    n = len(key)
    order = sorted(range(n), key=lambda i: (key[i].lower(), i))
    # inverse of decode: fill grid by rows, read columns in key order
    rows = [text[i:i + n] for i in range(0, len(text), n)]
    cols = []
    for c in range(n):
        cols.append("".join(row[c] for row in rows if c < len(row)))
    return "".join(cols[c] for c in order)


def columnar_decrypt_key(text: str, key: str) -> str:
    n = len(key)
    if n <= 1:
        return text
    order = sorted(range(n), key=lambda i: (key[i].lower(), i))
    return columnar_decode_order(text, order)


def columnar_crack(text: str, max_cols: int = 12, top: int = 5, time_limit: float = 8.0) -> List[Dict[str, Any]]:
    """Keyless columnar transposition breaker: exhaustive for small cols, annealing otherwise."""
    t0 = time.time()
    orig = str(text)
    L = len(orig)
    best: List[Dict[str, Any]] = []
    max_exhaust = 7
    for n in range(2, min(int(max_cols), max_exhaust) + 1):
        if n > L // 2:
            break
        if time.time() - t0 > time_limit:
            break
        # For irregular columns permutations matter; grow permutation list incrementally.
        import itertools
        for perm in itertools.permutations(range(n)):
            dec = columnar_decode_order(orig, perm)
            sc = quick_score(dec)
            item = {"method": "columnar", "cols": n, "order": list(perm), "key_order": "-".join(str(x) for x in perm), "plaintext": dec, "text": dec, "qscore": sc}
            if len(best) < 40 or sc > best[-1]["qscore"]:
                best.append(item)
                best.sort(key=lambda x: x["qscore"], reverse=True)
                best = best[:40]
            if time.time() - t0 > time_limit:
                break
    # Annealing / hill climbing for larger column counts.
    if time.time() - t0 < time_limit and max_cols > max_exhaust:
        rng = random.Random(12345)
        for n in range(max_exhaust + 1, min(int(max_cols), max(8, L // 8)) + 1):
            if time.time() - t0 > time_limit:
                break
            for _restart in range(3):
                perm = list(range(n))
                rng.shuffle(perm)
                dec = columnar_decode_order(orig, perm)
                cur = quick_score(dec)
                temp = 60.0
                for _it in range(2500):
                    if time.time() - t0 > time_limit:
                        break
                    i, j = rng.sample(range(n), 2)
                    perm[i], perm[j] = perm[j], perm[i]
                    sc = quick_score(columnar_decode_order(orig, perm))
                    if sc >= cur or rng.random() < math.exp((sc - cur) / max(1e-6, temp)):
                        cur = sc
                    else:
                        perm[i], perm[j] = perm[j], perm[i]
                    temp *= 0.997
                    if temp < 0.5:
                        temp = 0.5
                item = {"method": "columnar", "cols": n, "order": list(perm), "key_order": "-".join(str(x) for x in perm), "plaintext": columnar_decode_order(orig, perm), "text": columnar_decode_order(orig, perm)}
                item["qscore"] = quick_score(item["plaintext"])
                item["score"] = english_score(item["plaintext"])
                best.append(item)
    for it in best:
        if "score" not in it:
            it["score"] = english_score(it["text"])
    best.sort(key=lambda x: x["score"], reverse=True)
    out, seen = [], set()
    for it in best:
        key = re.sub(r"\s+", " ", it["text"].strip().lower())
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
        if len(out) >= top:
            break
    return out


# ---------------------------------------------------------------------------
# Monoalphabetic substitution (simulated annealing)
# ---------------------------------------------------------------------------
def substitution_decrypt_with_map(text: str, mapping: Dict[str, str]) -> str:
    out = []
    for ch in str(text):
        up = ch.upper()
        if up in _IDX:
            p = mapping.get(up, up)
            out.append(p if ch.isupper() else p.lower())
        else:
            out.append(ch)
    return "".join(out)


def substitution_break(text: str, time_limit: float = 9.0, restarts: int = 3, top: int = 5, seed: int = 1) -> List[Dict[str, Any]]:
    t0 = time.time()
    orig = str(text)
    letters = [c for c in orig if c.isalpha()]
    if len(letters) < 30:
        return []
    # Work on uppercased ciphertext; positions of letters in original string.
    ciph = [c.upper() for c in letters]
    n = len(ciph)
    counts = {c: 0 for c in A}
    for c in ciph:
        counts[c] += 1
    # Initial mapping: most frequent cipher letter -> E, etc.
    freq_order = sorted(A, key=lambda c: counts[c], reverse=True)
    eng_order = "ETAOINSHRDLCUMWFGYPBVKJXQZ"
    init_map: Dict[str, str] = {freq_order[i]: eng_order[i] for i in range(26)}
    rng = random.Random(seed)
    results: List[Dict[str, Any]] = []
    seen_maps = set()

    def decode_letters(mp: Dict[str, str]) -> str:
        return "".join(mp[c] for c in ciph)

    def score_map(mp: Dict[str, str]) -> float:
        return quick_score(decode_letters(mp))

    for restart in range(max(1, int(restarts))):
        if time.time() - t0 > time_limit:
            break
        if restart == 0:
            mp = dict(init_map)
        else:
            keys = list(A)
            vals = list(eng_order)
            rng.shuffle(vals)
            mp = dict(zip(keys, vals))
        cur = score_map(mp)
        best_mp, best_sc = dict(mp), cur
        temp = 55.0
        iters = 22000
        for it in range(iters):
            if it % 500 == 0 and time.time() - t0 > time_limit:
                break
            a, b = rng.sample(A, 2)
            if mp[a] == mp[b]:
                continue
            mp[a], mp[b] = mp[b], mp[a]
            sc = score_map(mp)
            delta = sc - cur
            if delta >= 0 or rng.random() < math.exp(delta / max(1e-6, temp)):
                cur = sc
                if sc > best_sc:
                    best_sc, best_mp = sc, dict(mp)
            else:
                mp[a], mp[b] = mp[b], mp[a]
            temp *= 0.99975
            if temp < 0.8:
                temp = 0.8
        key_sig = "".join(best_mp[c] for c in A)
        if key_sig in seen_maps:
            continue
        seen_maps.add(key_sig)
        # Greedy pairwise polish (all 325 swaps until no improvement).
        polished = True
        while polished:
            polished = False
            for i in range(26):
                if time.time() - t0 > time_limit:
                    break
                ca = A[i]
                for j in range(i + 1, 26):
                    cb = A[j]
                    best_mp[ca], best_mp[cb] = best_mp[cb], best_mp[ca]
                    sc = score_map(best_mp)
                    if sc > best_sc + 1e-9:
                        best_sc = sc
                        polished = True
                    else:
                        best_mp[ca], best_mp[cb] = best_mp[cb], best_mp[ca]
        dec = substitution_decrypt_with_map(orig, best_mp)
        results.append({
            "method": "substitution", "key": key_sig,
            "mapping": "".join(f"{c}->{best_mp[c]} " for c in A).strip(),
            "plaintext": dec, "text": dec, "score": english_score(dec), "qscore": best_sc,
        })
    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:top]


# ---------------------------------------------------------------------------
# Polybius / Bifid / Playfair / Hill / ADFGX
# ---------------------------------------------------------------------------
def _square(key: str = "", alphabet: str = "ABCDEFGHIKLMNOPQRSTUVWXYZ") -> List[str]:
    seen = set()
    alpha = alphabet
    out = []
    for ch in str(key).upper() + alpha:
        if ch in alpha and ch not in seen:
            seen.add(ch)
            out.append(ch)
    for ch in alpha:
        if ch not in seen:
            out.append(ch)
    return out


def polybius_decode(text: str, key: str = "", size: int = 5) -> str:
    if size == 5:
        square = _square(key, "ABCDEFGHIKLMNOPQRSTUVWXYZ")
        mapping = {str(i + 1) + str(j + 1): square[i * 5 + j] for i in range(5) for j in range(5)}
        mapping.update({str(i + 1) + "0": square[i * 5 + 4] for i in range(5)})  # 50 style alt for 55? keep
        raw = str(text)
        # Tokens: pairs of digits (1-5), or letters A-E for 5x5 notation.
        if re.fullmatch(r"[A-Ea-e\s]+", raw):
            digits = "".join(str(ord(c.upper()) - 64) for c in raw if c.strip())
        else:
            digits = re.sub(r"[^0-9]", "", raw)
        out = []
        for i in range(0, len(digits) - 1, 2):
            code = digits[i:i + 2]
            if code in mapping:
                out.append(mapping[code])
        return "".join(out)
    return ""


def bifid_decrypt(text: str, key: str = "", period: int = 5) -> str:
    square = _square(key, "ABCDEFGHIKLMNOPQRSTUVWXYZ")
    pos = {ch: (i // 5, i % 5) for i, ch in enumerate(square)}
    c = [ch for ch in str(text).upper() if ch in pos]
    out = []
    for start in range(0, len(c), max(1, period)):
        block = c[start:start + max(1, period)]
        coords = [pos[ch] for ch in block]
        # Flattened ciphertext coordinates [R1,C1,R2,C2,...] are exactly
        # (plaintext row digits + plaintext column digits).
        seq = [x for pair in coords for x in pair]
        n = len(block)
        for i in range(n):
            r = seq[i]
            col = seq[n + i]
            out.append(square[r * 5 + col])
    return "".join(out)


def playfair_square(key: str = "") -> List[str]:
    return _square(key, "ABCDEFGHIKLMNOPQRSTUVWXYZ")


def playfair_decrypt(text: str, key: str = "", strip_padding: bool = True) -> str:
    sq = playfair_square(key)
    pos = {ch: (i // 5, i % 5) for i, ch in enumerate(sq)}
    c = [ch for ch in str(text).upper().replace("J", "I") if ch in pos]
    if len(c) % 2:
        c = c[:-1]
    out = []
    for i in range(0, len(c), 2):
        a, b = c[i], c[i + 1]
        (r1, c1), (r2, c2) = pos[a], pos[b]
        if r1 == r2:
            out.append(sq[r1 * 5 + (c1 - 1) % 5])
            out.append(sq[r2 * 5 + (c2 - 1) % 5])
        elif c1 == c2:
            out.append(sq[((r1 - 1) % 5) * 5 + c1])
            out.append(sq[((r2 - 1) % 5) * 5 + c2])
        else:
            out.append(sq[r1 * 5 + c2])
            out.append(sq[r2 * 5 + c1])
    res = "".join(out)
    if strip_padding:
        if res.endswith("X") and len(res) % 2 == 0:
            res = res[:-1]
    return res


def playfair_crack(text: str, time_limit: float = 9.0, restarts: int = 2, top: int = 3) -> List[Dict[str, Any]]:
    """Keyless-ish Playfair hill climb over key square permutations."""
    t0 = time.time()
    orig = str(text)
    c = [ch for ch in orig.upper().replace("J", "I") if "A" <= ch <= "Z"]
    if len(c) % 2:
        c = c[:-1]
    if len(c) < 20:
        return []
    # Represent ciphertext as indices into standard alphabet ABCDEFGHIKLMNOPQRSTUVWXYZ.
    alphabet = "ABCDEFGHIKLMNOPQRSTUVWXYZ"
    idx = {ch: i for i, ch in enumerate(alphabet)}
    cidx = [idx[ch] for ch in c]
    pairs = [(cidx[i], cidx[i + 1]) for i in range(0, len(cidx), 2)]
    rng = random.Random(777)
    base_sq = list(alphabet)
    results = []

    def decrypt_indices(sq: List[str]) -> str:
        pos = {ch: (i // 5, i % 5) for i, ch in enumerate(sq)}
        out = []
        for a, b in pairs:
            r1, c1 = pos[alphabet[a]]
            r2, c2 = pos[alphabet[b]]
            if r1 == r2:
                out.append(sq[r1 * 5 + (c1 - 1) % 5]); out.append(sq[r2 * 5 + (c2 - 1) % 5])
            elif c1 == c2:
                out.append(sq[((r1 - 1) % 5) * 5 + c1]); out.append(sq[((r2 - 1) % 5) * 5 + c2])
            else:
                out.append(sq[r1 * 5 + c2]); out.append(sq[r2 * 5 + c1])
        return "".join(out)

    for restart in range(max(1, int(restarts))):
        if time.time() - t0 > time_limit:
            break
        sq = list(base_sq)
        if restart > 0:
            rng.shuffle(sq)
        cur = quick_score(decrypt_indices(sq))
        best_sq, best_sc = list(sq), cur
        temp = 80.0
        for it in range(9000):
            if it % 200 == 0 and time.time() - t0 > time_limit:
                break
            i, j = rng.sample(range(25), 2)
            sq[i], sq[j] = sq[j], sq[i]
            sc = quick_score(decrypt_indices(sq))
            if sc >= cur or rng.random() < math.exp((sc - cur) / max(1e-6, temp)):
                cur = sc
                if sc > best_sc:
                    best_sc, best_sq = sc, list(sq)
            else:
                sq[i], sq[j] = sq[j], sq[i]
            temp *= 0.9993
            if temp < 0.6:
                temp = 0.6
        key = "".join(best_sq)
        dec = decrypt_indices(best_sq)
        results.append({"method": "playfair", "key": key, "plaintext": dec, "text": dec, "score": english_score(dec), "qscore": best_sc})
    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:top]


def _det_mod(mat: List[List[int]], mod: int = 26) -> int:
    n = len(mat)
    if n == 1:
        return mat[0][0] % mod
    if n == 2:
        return (mat[0][0] * mat[1][1] - mat[0][1] * mat[1][0]) % mod
    # 3x3
    a, b, c = mat[0]
    d, e, f = mat[1]
    g, h, i = mat[2]
    return (a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)) % mod


def _inv_matrix_mod(mat: List[List[int]], mod: int = 26) -> Optional[List[List[int]]]:
    det = _det_mod(mat, mod)
    if math.gcd(det, mod) != 1:
        return None
    dinv = pow(det, -1, mod)
    n = len(mat)
    if n == 2:
        return [[mat[1][1] * dinv % mod, -mat[0][1] * dinv % mod],
                [-mat[1][0] * dinv % mod, mat[0][0] * dinv % mod]]
    # 3x3 cofactors
    cof = [[0] * 3 for _ in range(3)]
    for i in range(3):
        for j in range(3):
            sub = [[mat[r][c] for c in range(3) if c != j] for r in range(3) if r != i]
            cof[i][j] = ((-1) ** (i + j)) * _det_mod(sub, mod) % mod
    adj = [[cof[j][i] for j in range(3)] for i in range(3)]
    return [[adj[i][j] * dinv % mod for j in range(3)] for i in range(3)]


def hill_decrypt(text: str, matrix: Sequence[Sequence[int]]) -> str:
    mat = [[int(x) % 26 for x in row] for row in matrix]
    n = len(mat)
    inv = _inv_matrix_mod(mat, 26)
    if inv is None:
        return ""
    c = [_IDX[c] for c in _letters_only(text)]
    # Pad/truncate to multiple of n.
    if len(c) % n:
        c = c[: len(c) - (len(c) % n)]
    out = []
    for i in range(0, len(c), n):
        vec = c[i:i + n]
        for r in range(n):
            out.append(A[sum(inv[r][j] * vec[j] for j in range(n)) % 26])
    return "".join(out)


def adfgx_decrypt(text: str, polybius_key: str = "", column_key: str = "", alphabet: str = "ADFGX") -> str:
    # Undo columnar transposition, then read pairs via Polybius square.
    transposed = columnar_decrypt_key(text, column_key) if column_key else text
    if len(alphabet) == 5:
        square = _square(polybius_key, "ABCDEFGHIKLMNOPQRSTUVWXYZ")
    else:
        square = _square(polybius_key, "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
    size = len(alphabet)
    pos = {alphabet[i] + alphabet[j]: square[i * size + j] for i in range(size) for j in range(size)}
    raw = [ch for ch in str(transposed).upper() if ch in alphabet]
    out = []
    for i in range(0, len(raw) - 1, 2):
        code = raw[i] + raw[i + 1]
        if code in pos:
            out.append(pos[code])
    return "".join(out)


def keyboard_shift_decrypt(text: str, shift: int = 1) -> str:
    rows = ["qwertyuiop", "asdfghjkl", "zxcvbnm"]
    mapping = {}
    for row in rows:
        for i, ch in enumerate(row):
            j = (i - shift) % len(row)
            mapping[ch] = row[j]
            mapping[ch.upper()] = row[j].upper()
    return "".join(mapping.get(ch, ch) for ch in text)


def keyboard_shift_crack(text: str, top: int = 5) -> List[Dict[str, Any]]:
    res = []
    for shift in range(1, 10):
        dec = keyboard_shift_decrypt(text, shift)
        res.append({"method": "keyboard", "shift": shift, "key": str(shift), "plaintext": dec, "text": dec, "score": english_score(dec)})
    res.sort(key=lambda x: x["score"], reverse=True)
    return res[:top]


# ---------------------------------------------------------------------------
# Composite dispatcher
# ---------------------------------------------------------------------------
_FLAG_RE = re.compile(r"(?i)\b(?:flag|ctf|key|pass|password)\{[^\}\r\n]{1,100}\}")
_B64_CHARS_RE = re.compile(r"^[A-Za-z0-9+/=_-]{24,}$")
_HEX_CHARS_RE = re.compile(r"^[0-9a-fA-F]{32,}$")


def _unwrap_candidate_text(text: Any) -> Tuple[str, bool]:
    """Normalize bytes / b'...' repr to clean str. Returns (text, is_binary)."""
    if isinstance(text, (bytes, bytearray)):
        b = bytes(text)
        for enc in ("utf-8", "gb18030"):
            try:
                return b.decode(enc, errors="strict"), False
            except Exception:
                continue
        return b.hex()[:200], True
    s = str(text if text is not None else "").strip()
    if len(s) >= 3 and s[0] == "b" and s[1] in ("'", '"') and s[-1] == s[1]:
        try:
            import ast
            val = ast.literal_eval(s)
            if isinstance(val, bytes):
                return _unwrap_candidate_text(val)
        except Exception:
            pass
    return s, False


def verify_plaintext_candidate(text: Any, runner_up_text: Any = "") -> Dict[str, Any]:
    """High-confidence heuristic check before submitting a decoded candidate.

    Prevents 'top-1 brute-force false positive' and 'only outer base64 layer
    decoded' mistakes. Returns {verified, clean_text, reason[, extracted]}.
    """
    s, is_binary = _unwrap_candidate_text(text)
    clean = s.strip()
    if is_binary:
        return {"verified": False, "clean_text": clean, "reason": "binary bytes, not UTF-8 text; check file_magic/extract or keep decoding"}

    flag_m = _FLAG_RE.search(clean)
    if flag_m:
        return {"verified": True, "clean_text": clean, "extracted": flag_m.group(0), "reason": "explicit flag/token format wrapper matched"}

    non_ws = re.sub(r"\s+", "", clean)
    if len(non_ws) < 4:
        # Short Chinese term (2-3 chars) without spaces, e.g. a name answer.
        ch_short = sum(1 for x in clean if "\u4e00" <= x <= "\u9fff")
        if ch_short >= 2 and ch_short == len(non_ws):
            return {"verified": True, "clean_text": clean, "reason": "short Chinese term (confirm it directly answers the question)"}
        return {"verified": False, "clean_text": clean, "reason": "decoded text too short to trust (<4 non-space chars)"}

    printable = sum(1 for x in clean if x.isprintable() or x in "\r\n\t") / len(clean)
    if printable < 0.96 or "\ufffd" in clean:
        return {"verified": False, "clean_text": clean, "reason": "contains non-printable/control chars or mojibake"}

    # Residual encoding layer check: whole blob is a single base64/hex token.
    compact = re.sub(r"\s+", "", clean)
    if re.fullmatch(r"\S+", clean) and (_HEX_CHARS_RE.fullmatch(compact) or _B64_CHARS_RE.fullmatch(compact)):
        return {"verified": False, "clean_text": clean, "reason": "still looks like an undecoded base64/hex string; decode at least one more layer and re-verify"}

    # Chinese-dominant text.
    ch = sum(1 for x in clean if "\u4e00" <= x <= "\u9fff")
    if ch >= 6 and ch / len(non_ws) >= 0.5:
        common = sum(1 for x in clean if x in _COMMON_CN)
        if common / ch >= 0.25:
            return {"verified": True, "clean_text": clean, "reason": "coherent Chinese text with common-character support"}
        return {"verified": False, "clean_text": clean, "reason": "mostly rare/garbled CJK characters, likely false decryption"}

    # Short pure-Chinese phrase (2-5 chars plus punctuation).
    if 2 <= ch < 6 and ch / len(non_ws) >= 0.6:
        return {"verified": True, "clean_text": clean, "reason": "short Chinese phrase (confirm it directly answers the question)"}

    # English / Latin text.
    letters = re.sub(r"[^A-Za-z]", "", clean)
    if len(letters) < 4:
        return {"verified": False, "clean_text": clean, "reason": "too few letters for reliable language verification"}

    words = re.findall(r"[A-Za-z]+", clean.lower())
    es = english_score(clean[:1200])
    _ensure_ngrams()
    if len(letters) < 12 and len(words) <= 2:
        w0 = words[0] if words else ""
        if w0 in _WORD or (len(words) == 2 and words[0] in _WORD and words[1] in _WORD):
            return {"verified": True, "clean_text": clean, "reason": "known short English word candidate"}
        return {"verified": False, "clean_text": clean, "reason": "short letter token is not a known dictionary word"}

    known = sum(1 for w in words if w in _WORD) if words else 0
    known_ratio = known / max(1, len(words))
    if known_ratio < 0.50 or es < -4950.0:
        return {"verified": False, "clean_text": clean, "reason": f"weak English fit (dict_ratio={known_ratio:.2f}, lang_score={es:.0f}); likely brute-force false positive"}

    # When multiple candidates are compared, require clear separation from runner-up.
    if runner_up_text:
        rs, rbin = _unwrap_candidate_text(runner_up_text)
        if not rbin:
            es2 = english_score(rs[:1200])
            if es2 > -4950.0 and abs(es - es2) < 60.0 and es2 >= es - 20.0:
                return {"verified": False, "clean_text": clean, "reason": "top two plaintext candidates have nearly tied language scores; disambiguate with question context"}

    return {"verified": True, "clean_text": clean, "reason": f"strong English text fit (dict_ratio={known_ratio:.2f}, lang_score={es:.0f})"}


def _annotate_verified_candidates(cands: List[Dict[str, Any]]) -> None:
    for idx, c in enumerate(cands):
        txt = c.get("text") or c.get("plaintext") or ""
        runner = ""
        if idx + 1 < len(cands):
            runner = cands[idx + 1].get("text") or cands[idx + 1].get("plaintext") or ""
        v = verify_plaintext_candidate(txt, runner_up_text=runner)
        c["verified"] = bool(v.get("verified"))
        c["verify_reason"] = v.get("reason", "")
        c["clean_text"] = v.get("clean_text", str(txt))


def solve_classical(text: str, time_limit: float = 14.0, heavy: bool = True, top: int = 8) -> List[Dict[str, Any]]:
    """Run a broad classical-cipher search and return ranked candidates.

    Each item: {method, key/params, plaintext/text, score}. Tries fast
    substitution/transposition attacks first, then Vigenere/Beaufort/autokey,
    then heavy monoalphabetic substitution / Playfair / columnar annealing.
    """
    t0 = time.time()
    orig = str(text)
    letters = _letters_only(orig)
    n = len(letters)
    pool: List[Dict[str, Any]] = []

    def add_many(items: Sequence[Dict[str, Any]], max_take: int = 3) -> None:
        for it in items[:max_take]:
            pool.append(it)

    if n == 0:
        return []
    # Fast candidates.
    add_many(caesar_candidates(orig, top=3))
    add_many(affine_candidates(orig, top=3))
    # atbash + rot13
    for name, dec in (("atbash", atbash_text(orig)), ("rot13", _shift_text(orig, 13))):
        pool.append({"method": name, "key": name, "plaintext": dec, "text": dec, "score": english_score(dec)})
    add_many(rail_fence_crack(orig, top=3))
    add_many(keyboard_shift_crack(orig, top=2))

    # Check if any quick candidate already looks clearly English.
    best_quick = max((x["score"] for x in pool), default=-1e9)
    # For long-ish text with low IC, polyalphabetic is likely; otherwise still
    # try periodic quickly (bounded) unless a fast candidate is already very good.
    ic = _index_of_coincidence(letters)
    if n >= 16:
        remain = time_limit - (time.time() - t0)
        if best_quick < -3050 or ic < 0.060:
            add_many(periodic_break(orig, modes=("vigenere", "beaufort", "variant"), max_keylen=min(16, max(2, n // 4)), top=4, time_limit=min(5.5, max(1.0, remain * 0.45))), max_take=4)
            remain = time_limit - (time.time() - t0)
            if remain > 1.0:
                add_many(porta_crack(orig, max_keylen=min(10, max(2, n // 5)), top=2, time_limit=min(2.0, remain * 0.4)), max_take=2)
            remain = time_limit - (time.time() - t0)
            if remain > 1.2:
                add_many(autokey_crack(orig, max_keylen=min(10, max(2, n // 5)), top=3, time_limit=min(3.5, remain * 0.5)), max_take=3)
    remain = time_limit - (time.time() - t0)
    if remain > 1.0:
        add_many(columnar_crack(orig, max_cols=min(10, max(3, n // 6)), top=3, time_limit=min(3.5, remain * 0.45)), max_take=3)
    remain = time_limit - (time.time() - t0)
    if heavy and n >= 35 and remain > 1.5:
        # Transposition preserves frequency; if best score still weak, try
        # substitution solver (expensive).
        best_so_far = max((x["score"] for x in pool), default=-1e9)
        if best_so_far < -2850:
            add_many(substitution_break(orig, time_limit=min(6.0, max(1.0, remain * 0.55)), restarts=2, top=3), max_take=3)
            remain = time_limit - (time.time() - t0)
        if remain > 1.0 and len(orig) <= 120 and best_so_far < -2900:
            add_many(playfair_crack(orig, time_limit=min(3.0, remain * 0.5), restarts=1, top=2), max_take=2)

    # Deduplicate by normalized plaintext, keep best scoring method for it.
    best_by_text: Dict[str, Dict[str, Any]] = {}
    for it in pool:
        dec = it.get("plaintext") or it.get("text") or ""
        canon = re.sub(r"\s+", " ", dec.strip().lower())
        if not canon:
            continue
        if canon not in best_by_text or it.get("score", -1e9) > best_by_text[canon].get("score", -1e9):
            best_by_text[canon] = it
    out = list(best_by_text.values())
    out.sort(key=lambda x: x.get("score", -1e9), reverse=True)
    top_items = out[:top]
    _annotate_verified_candidates(top_items)
    return top_items


def _index_of_coincidence(letters: str) -> float:
    n = len(letters)
    if n < 2:
        return 0.0
    vals = {}
    for c in letters:
        vals[c] = vals.get(c, 0) + 1
    return sum(v * (v - 1) for v in vals.values()) / (n * (n - 1))


# ---------------------------------------------------------------------------
# Mystery binary / encoded "材料" blob triage
# ---------------------------------------------------------------------------
def _shannon_entropy(data: bytes) -> float:
    if not data:
        return 0.0
    from collections import Counter
    c = Counter(data)
    n = len(data)
    return -sum((v / n) * math.log2(v / n) for v in c.values())


def _magic_name(data: bytes) -> str:
    sigs = [
        (b"%PDF", "pdf"), (b"PK\x03\x04", "zip/docx/xlsx"), (b"PK\x05\x06", "zip-empty"),
        (b"\x1f\x8b", "gzip"), (b"BZh", "bzip2"), (b"\xfd7zXZ\x00", "xz"),
        (b"\x28\xb5\x2f\xfd", "zstd"), (b"\x04\"M\x18", "lz4"), (b"\x89PNG\r\n\x1a\n", "png"),
        (b"\xff\xd8\xff", "jpeg"), (b"GIF8", "gif"), (b"7z\xbc\xaf\x27\x1c", "7z"),
        (b"Rar!\x1a\x07", "rar"), (b"\x7fELF", "elf"), (b"MZ", "pe"), (b"SQLite format 3", "sqlite"),
        (b"RIFF", "riff"), (b"OggS", "ogg"), (b"ID3", "mp3"), (b"{\\rtf", "rtf"),
    ]
    for sig, name in sigs:
        if data.startswith(sig):
            return name
    return ""


_COMMON_CN = set(
    "的一是不了在人有我他这为之大来以个中上们到说国和地也子时道出而要于就下得可你年生自会那后能对着事其里所去行过家十用发天如然作方成者多日都三小军二无同么经法当起与好看学进种将还分此心前面又定见只主没公从"
    "客户贷款计划本周付款冷库改造回访新港分行万元列入多少已经进行问题答案明文密码密钥加密解密材料数据。，？！：；、“”（）"
)


def _looks_like_chinese_text(txt: str) -> bool:
    chinese = sum(1 for c in txt if "\u4e00" <= c <= "\u9fff")
    if chinese < 3:
        return False
    common = sum(1 for c in txt if c in _COMMON_CN)
    punct = sum(1 for c in txt if c in "，。？！：；、“”（）")
    # Random bytes decoded as UTF-8/GB18030 occasionally form 5-10 rare CJK
    # codepoints; require common characters/punctuation to avoid false hits.
    return common >= 2 or (common >= 1 and punct >= 1) or (chinese >= 8 and punct >= 1)


def _readable_kind(data: bytes) -> Optional[Dict[str, Any]]:
    """Return {encoding, text, chinese, printable} if bytes look like readable text."""
    if not data or len(data) < 8:
        return None
    for enc in ("utf-8", "gb18030", "utf-16-le", "utf-16-be"):
        try:
            txt = data.decode(enc)
        except Exception:
            continue
        if len(txt) < 4:
            continue
        printable = sum(1 for c in txt if c.isprintable() or c in "\r\n\t") / len(txt)
        chinese = sum(1 for c in txt if "\u4e00" <= c <= "\u9fff")
        if enc.startswith("utf-16") and (printable < 0.98 or chinese < 4):
            continue
        if _looks_like_chinese_text(txt):
            if printable >= 0.85:
                return {"encoding": enc, "text": txt, "chinese": chinese, "printable": round(printable, 3)}
        elif enc == "utf-8" and printable >= 0.95 and len(txt) >= 12:
            # ASCII / Latin text only (classical ciphertext or plaintext).
            return {"encoding": enc, "text": txt, "chinese": chinese, "printable": round(printable, 3)}
    return None


def _decompress_bytes(data: bytes) -> List[Dict[str, Any]]:
    """Try common compressors (incl. raw deflate / brotli / zstd / lz4)."""
    out: List[Dict[str, Any]] = []
    import gzip as _gzip
    attempts = [
        ("gzip", lambda b: _gzip.decompress(b)),
        ("zlib", lambda b: zlib.decompress(b)),
        ("raw_deflate", lambda b: zlib.decompress(b, -15)),
        ("bz2", lambda b: bz2.decompress(b)),
        ("lzma", lambda b: lzma.decompress(b)),
    ]
    try:
        import brotli as _brotli
        attempts.append(("brotli", lambda b: _brotli.decompress(b)))
    except Exception:
        pass
    try:
        import zstandard as _zstd
        def _zdec(b):
            d = _zstd.ZstdDecompressor()
            try:
                return d.decompress(b)
            except Exception:
                return d.stream_reader(b).read()
        attempts.append(("zstd", _zdec))
    except Exception:
        pass
    try:
        import lz4.frame as _lz4
        attempts.append(("lz4", lambda b: _lz4.decompress(b)))
    except Exception:
        pass
    for name, fn in attempts:
        try:
            dec = fn(data)
            if dec and len(dec) <= 50_000_000:
                out.append({"method": name, "bytes": dec, "length": len(dec)})
        except Exception:
            pass
    return out


def _quick_text_candidate(data: bytes) -> Optional[Dict[str, Any]]:
    """Fast readable-text check used in transform brute force."""
    if not data:
        return None
    # cheap prefilter: UTF-8 Chinese / ASCII / GBK-range bytes must dominate
    plausible = sum(1 for b in data if 0x20 <= b <= 0x7E or b in (9, 10, 13) or 0x80 <= b <= 0xEF)
    if plausible / len(data) < 0.82:
        return None
    r = _readable_kind(data)
    if not r:
        return None
    if r["chinese"] >= 3 or (r["printable"] >= 0.95 and r["encoding"] == "utf-8"):
        return r
    return None


def analyze_blob(text: str, hint: str = "", max_candidates: int = 10, time_budget: float = 18.0) -> Dict[str, Any]:
    """Systematically inspect a mystery "材料" payload: base64/hex layers, entropy,
    file magic, compression, byte transforms and question-derived simple keys.

    Returns a compact dict with readable candidates (if any) and a triage summary.
    Designed for Chinese/English CTF-style prompts where the cipher type is NOT named.
    """
    import base64 as _b64, binascii as _binascii
    raw_text = str(text or "").strip()
    # Extract the longest payload-like token if the caller passed the whole prompt.
    tokens = re.findall(r"[A-Za-z0-9+/=_-]{24,}|[0-9a-fA-F\s]{48,}", raw_text)
    blob = max(tokens, key=len) if tokens else raw_text
    blob_clean = re.sub(r"\s+", "", blob)
    layers: List[Dict[str, Any]] = []
    candidates: List[Dict[str, Any]] = []
    logs: Dict[str, Any] = {}
    t_start = time.time()
    # Collect broadly and truncate ONLY AFTER ranking/verification; never let
    # early garbage brute-force candidates occupy the caller's max_candidates slots.
    _MAX_COLLECT = 80

    # Load word/ngram dictionaries BEFORE any candidate filtering or scoring
    # (otherwise first-variant known-word ratio is computed against an empty _WORD).
    _ensure_ngrams()

    def add_cand(method: str, data: bytes, readable: Optional[Dict[str, Any]] = None):
        _ensure_ngrams()
        r = readable or _readable_kind(data)
        if r:
            txt = str(r["text"])[:4000]
            ch_n = int(r.get("chinese", 0) or 0)
            if ch_n >= 3:
                common = sum(1 for x in txt if x in _COMMON_CN)
                if common / max(1, ch_n) < 0.15 and "flag" not in txt.lower():
                    return
            else:
                # Filter pure-ASCII symbol garbage produced by blind transforms.
                words = re.findall(r"[A-Za-z]{2,}", txt.lower())
                known = sum(1 for w in words if w in _WORD)
                kr = known / max(1, len(words)) if words else 0.0
                if not _FLAG_RE.search(txt) and (not words or kr < 0.20):
                    return
            cand = {"method": method, "encoding": r["encoding"], "chinese": r["chinese"],
                    "text": txt}
            if len(candidates) < _MAX_COLLECT and all(c["text"][:200] != cand["text"][:200] for c in candidates):
                cand["verified"] = bool(verify_plaintext_candidate(txt).get("verified"))
                candidates.append(cand)

    # 1) Direct decode of the visible token.
    variants: List[Dict[str, Any]] = []
    if re.fullmatch(r"[0-9a-fA-F]+", blob_clean) and len(blob_clean) % 2 == 0 and len(blob_clean) >= 32:
        try:
            variants.append({"layer": "hex", "bytes": bytes.fromhex(blob_clean)})
        except Exception:
            pass
    if re.fullmatch(r"[A-Za-z0-9+/=_-]+", blob_clean) and len(blob_clean) >= 16:
        s = blob_clean.replace("-", "+").replace("_", "/")
        s += "=" * ((4 - len(s) % 4) % 4)
        try:
            variants.append({"layer": "base64", "bytes": _b64.b64decode(s)})
        except Exception:
            pass
    if re.fullmatch(r"[A-Z2-7=]+", blob_clean) and len(blob_clean) >= 16:
        try:
            s = blob_clean + "=" * ((8 - len(blob_clean) % 8) % 8)
            variants.append({"layer": "base32", "bytes": _b64.b32decode(s)})
        except Exception:
            pass
    # Plain bytes only when no structured decode succeeded; otherwise the visible
    # base64/hex token itself would be falsely reported as "readable text".
    if not any(v["layer"] in ("base64", "hex", "base32") for v in variants):
        variants.append({"layer": "text-bytes", "bytes": blob_clean.encode("utf-8", "ignore")})

    # 2) Base64 alphabet variants (rotated / reversed / swapped-case / crypt-style).
    if re.fullmatch(r"[A-Za-z0-9+/=_-]+", blob_clean) and len(blob_clean) >= 32:
        STD = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        alts = [("b64_rev", STD[::-1]), ("b64_swapcase", STD[26:52] + STD[:26] + STD[52:]),
                ("b64_bcrypt", "./ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"),
                ("b64_crypt", "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")]
        for k in range(1, 64):
            alts.append((f"b64_rot{k}", STD[k:] + STD[:k]))
        src = blob_clean.replace("-", "+").replace("_", "/")
        for name, alpha in alts:
            try:
                t = src.translate(str.maketrans(alpha, STD))
                t += "=" * ((4 - len(t) % 4) % 4)
                b = _b64.b64decode(t)
                if _readable_kind(b) or _magic_name(b) or _decompress_bytes(b):
                    variants.append({"layer": name, "bytes": b, "alt": True})
            except Exception:
                continue

    # 2.5) Expand nested base64/hex string layers (up to 3 total decode hops) so
    # base64(base64(text)), hex(base64(text)), etc. reach the real inner payload
    # instead of feeding an intermediate base64 string into classical crackers.
    queue: List[Tuple[str, bytes, int, bool]] = [
        (str(v["layer"]), bytes(v["bytes"]), 0, bool(v.get("alt"))) for v in variants
    ]
    expanded_variants: List[Dict[str, Any]] = []
    expanded_seen = set()
    while queue:
        layer_name, bval, depth, is_alt = queue.pop(0)
        if not bval or len(bval) < 4:
            continue
        bh = hashlib.md5(bval).hexdigest()
        if bh in expanded_seen:
            continue
        expanded_seen.add(bh)
        expanded_variants.append({"layer": layer_name, "bytes": bval, "alt": is_alt})
        if depth >= 2:
            continue
        try:
            txt_probe = bval.decode("ascii").strip()
        except Exception:
            txt_probe = ""
        if not txt_probe or len(txt_probe) < 16 or not re.fullmatch(r"\S+", txt_probe):
            continue
        nested: List[Tuple[str, bytes]] = []
        if re.fullmatch(r"[0-9a-fA-F]+", txt_probe) and len(txt_probe) % 2 == 0 and len(txt_probe) >= 32:
            try:
                nb = bytes.fromhex(txt_probe)
                if nb and nb != bval:
                    nested.append((layer_name + "->hex", nb))
            except Exception:
                pass
        if re.fullmatch(r"[A-Za-z0-9+/=_-]+", txt_probe):
            s_probe = txt_probe.replace("-", "+").replace("_", "/")
            s_probe += "=" * ((4 - len(s_probe) % 4) % 4)
            try:
                nb = _b64.b64decode(s_probe)
                if nb and len(nb) >= 4 and nb != bval:
                    nested.append((layer_name + "->base64", nb))
            except Exception:
                pass
        for nl, nb in nested:
            if _readable_kind(nb) or _magic_name(nb):
                queue.append((nl, nb, depth + 1, is_alt))
    # Process primary decodes (priority A) before exotic base64 alphabets (priority B).
    variants = sorted(expanded_variants, key=lambda v: 1 if v.get("alt") else 0)

    # 3) Two-pass per-variant analysis.
    # Pass 1 (fast, no brute force): metadata, direct readable text and decompress
    # on ALL variants BEFORE any heavy cracking runs, so real decoded answers
    # always enter the candidate pool without being crowded out by garbage.
    seen_hashes = set()
    primary_variants: List[Dict[str, Any]] = []
    for var in variants:
        data = var["bytes"]
        if not data or len(data) < 8:
            continue
        h = hashlib.md5(data).hexdigest() if "hashlib" in globals() else str(len(data))
        if h in seen_hashes:
            continue
        seen_hashes.add(h)
        info = {
            "layer": var["layer"], "length": len(data),
            "entropy": round(_shannon_entropy(data), 3),
            "head_hex": data[:24].hex(), "magic": _magic_name(data),
            "mod16": len(data) % 16,
            "strings": [x.decode("ascii", "ignore")[:60] for x in re.findall(rb"[ -~]{5,}", data)[:5]],
        }
        layers.append(info)
        primary_variants.append(var)

        r = _readable_kind(data)
        if r and r.get("encoding") == "utf-8":
            txt = r["text"]
            if r.get("chinese", 0) >= 3:
                add_cand(f"{var['layer']}->text", data, r)
            elif r.get("printable", 0) >= 0.93:
                words = re.findall(r"[A-Za-z]{2,}", txt.lower())
                known = sum(1 for w in words if w in _WORD)
                if len(words) >= 2 and known / max(1, len(words)) >= 0.50 and english_score(txt[:800]) > -4950:
                    add_cand(f"{var['layer']}->text", data, r)
        for d in _decompress_bytes(data):
            info.setdefault("decompressed", []).append({"method": d["method"], "length": d["length"]})
            r2 = _readable_kind(d["bytes"])
            if r2 and r2.get("encoding") == "utf-8":
                add_cand(f"{var['layer']}->{d['method']}", d["bytes"], r2)
            elif _magic_name(d["bytes"]):
                info.setdefault("decompressed_magic", []).append(_magic_name(d["bytes"]))

    # Pass 2 (heavy, strictly budgeted): run only if Pass 1 found no verified text.
    crack_calls = 0
    for var in primary_variants:
        if any(c.get("verified") for c in candidates):
            break
        if (time.time() - t_start) > time_budget:
            break
        data = var["bytes"]
        alt_skip_now = bool(var.get("alt"))
        if alt_skip_now and any(c.get("verified") for c in candidates):
            continue
        r = _readable_kind(data)
        if r and r.get("encoding") == "utf-8":
            txt = r["text"]
            stripped = txt.strip()
            is_b64_token = bool(re.fullmatch(r"\S+", stripped)) and bool(_B64_CHARS_RE.fullmatch(stripped))
            if not is_b64_token and crack_calls < 8:
                words = re.findall(r"[A-Za-z]{2,}", txt.lower())
                known = sum(1 for w in words if w in _WORD)
                is_direct_en = bool(len(words) >= 2 and known / max(1, len(words)) >= 0.50 and english_score(txt[:800]) > -4950)
                is_direct_cn = r.get("chinese", 0) >= 3
                if not is_direct_en and not is_direct_cn:
                    crack_calls += 1
                    elapsed_b = time.time() - t_start
                    tl = max(0.6, min(3.0, time_budget - elapsed_b))
                    for sol in solve_classical(txt, time_limit=tl, heavy=True, top=3):
                        sol_txt = str(sol.get("plaintext") or "")
                        add_cand(f"{var['layer']}->{sol.get('method')}", sol_txt.encode("utf-8", "ignore"))
        # byte-level transforms (UTF-8 candidates only, to avoid GBK false Chinese)
        if len(data) <= 200_000 and not any(c.get("verified") for c in candidates):
            transforms = [("reverse", data[::-1]), ("not", bytes(255 - b for b in data))]
            bitrev_tbl = getattr(analyze_blob, "_bitrev_tbl", None)
            if bitrev_tbl is None:
                bitrev_tbl = bytes(int(f"{i:08b}"[::-1], 2) for i in range(256))
                analyze_blob._bitrev_tbl = bitrev_tbl
            transforms.append(("bitrev", bytes(bitrev_tbl[b] for b in data)))
            transforms.append(("nibble_swap", bytes(((b << 4) | (b >> 4)) & 0xFF for b in data)))
            for name, x in transforms:
                r2 = _readable_kind(x)
                if r2 and r2.get("encoding") == "utf-8":
                    add_cand(f"{var['layer']}->{name}", x, r2)
            for k in range(256):
                if any(c.get("verified") for c in candidates) or (time.time() - t_start) > time_budget:
                    break
                x = bytes(b ^ k for b in data)
                r2 = _quick_text_candidate(x)
                if r2 and r2.get("encoding") == "utf-8":
                    add_cand(f"{var['layer']}->xor{k}", x, r2)
                x = bytes((b - k) % 256 for b in data)
                r2 = _quick_text_candidate(x)
                if r2 and r2.get("encoding") == "utf-8":
                    add_cand(f"{var['layer']}->sub{k}", x, r2)
                x = bytes((b + k) % 256 for b in data)
                r2 = _quick_text_candidate(x)
                if r2 and r2.get("encoding") == "utf-8":
                    add_cand(f"{var['layer']}->add{k}", x, r2)

    # 4) Hint/question-derived simple keys (XOR/add/sub/RC4/AES-CTR) on the main decoded layer.
    if hint and variants and not any(c.get("verified") for c in candidates) and (time.time() - t_start) <= time_budget:
        main = next((v["bytes"] for v in variants if v["layer"] == "base64"), variants[0]["bytes"])
        hint_text = str(hint)
        keys: List[str] = []
        for w in re.findall(r"[\u4e00-\u9fff]{2,12}", hint_text) + re.findall(r"[A-Za-z0-9_]{3,24}", hint_text):
            if w not in keys:
                keys.append(w)
        keys = keys[:24]
        logs["hint_keys_tried"] = keys[:12]
        for ks in keys:
            for kb in (ks.encode("utf-8"), ks.encode("gb18030", "ignore")):
                if not kb:
                    continue
                rep = (kb * (len(main) // len(kb) + 1))[:len(main)]
                add_cand(f"hint_xor[{ks}]", bytes(a ^ b for a, b in zip(main, rep)))
                add_cand(f"hint_sub[{ks}]", bytes((a - b) % 256 for a, b in zip(main, rep)))
                add_cand(f"hint_add[{ks}]", bytes((a + b) % 256 for a, b in zip(main, rep)))
                try:
                    from Crypto.Cipher import ARC4
                    add_cand(f"hint_rc4[{ks}]", ARC4.new(kb).decrypt(main))
                    kh = hashlib.sha256(kb).digest()
                    from Crypto.Cipher import AES
                    c = AES.new(kh, AES.MODE_CTR, nonce=b"", initial_value=b"\0" * 16)
                    add_cand(f"hint_aesctr_sha256[{ks}]", c.decrypt(main))
                except Exception:
                    pass

    # Rank readable candidates: genuine Chinese text first, then English by
    # language-model score (so real plaintext beats plausible-looking gibberish).
    def _cand_rank(c: Dict[str, Any]):
        _ensure_ngrams()
        txt = str(c.get("text", ""))
        ch = sum(1 for x in txt if "\u4e00" <= x <= "\u9fff")
        if ch >= 3:
            common = sum(1 for x in txt if x in _COMMON_CN)
            return (2, common * 100 + ch + min(len(txt), 200) * 0.1)
        try:
            words = re.findall(r"[A-Za-z]+", txt.lower())
            known = sum(1 for w in words if w in _WORD)
            base = float(english_score(txt[:1200]))
            if len(words) >= 2:
                base += 900.0 * (known / len(words)) + 200.0 * min(len(words), 4)
            elif len(words) == 1 and len(words[0]) > 14:
                base -= 1500.0
            return (1, base)
        except Exception:
            return (0, 0.0)

    _annotate_verified_candidates(candidates)
    base_rank = _cand_rank
    candidates.sort(key=lambda c: (1 if c.get("verified") else 0, base_rank(c)), reverse=True)
    top_cands = candidates[:max_candidates]
    _annotate_verified_candidates(top_cands)
    verified_list = [c for c in top_cands if c.get("verified")]
    top_verified = verified_list[0]["clean_text"] if verified_list else ""
    extracted_flag = ""
    if verified_list and verified_list[0].get("extracted"):
        extracted_flag = verified_list[0]["extracted"]

    # Decide likely encrypted / next advice.
    main_info = layers[0] if layers else {}
    ent = main_info.get("entropy", 0.0)
    likely_encrypted = bool(main_info) and ent >= 7.2 and not candidates and not main_info.get("magic")
    if candidates:
        summary = (
            f"Found {len(candidates)} readable candidate(s); top method={candidates[0]['method']}; "
            f"verified plaintext count={len(verified_list)}"
        )
    elif likely_encrypted:
        summary = (f"No readable content recovered: payload length={main_info.get('length')}, entropy={ent} "
                   f"(near-random). Tried standard/base64-alphabet decoders, common decompressors, single-byte and hint-derived XOR/RC4/AES-CTR. "
                   f"This looks like strong encryption/keyed stream data; missing key or scheme hint.")
    else:
        summary = "No readable candidate found; inspect layers/strings for clues."
    return {
        "summary": summary,
        "likely_encrypted": likely_encrypted,
        "layers": layers[:6],
        "logs": logs,
        "candidates": top_cands,
        "top_verified": top_verified,
        "verified_count": len(verified_list),
        "extracted_flag": extracted_flag,
        "advice": ("If no scheme/key is given and payload is high-entropy with no magic, do not fabricate a numeric answer; "
                   "verify whether the prompt omitted a key/hint, then answer conservatively (e.g. 无法确定).") if likely_encrypted else (
            ("A candidate passed verified checks (see top_verified). Confirm it matches the exact requested output format/scope; "
             + (f"task mentions flag extraction -> extracted_flag={extracted_flag}. " if extracted_flag else " ")
             + "If it is only an intermediate layer or wrong scope, keep decoding.")
            if top_verified else
            "No candidate passed strict verification yet; decode another base64/hex layer or try the next key/method before answering."
        ),
    }


def _mod_inv_matrix256(mat: List[List[int]]) -> Optional[List[List[int]]]:
    """Gauss-Jordan inverse of a small matrix modulo 256 (requires odd det)."""
    k = len(mat)
    a = []
    for i in range(k):
        row = [int(mat[i][j]) % 256 for j in range(k)] + [1 if i == j else 0 for j in range(k)]
        a.append(row)
    for col in range(k):
        piv = None
        for r in range(col, k):
            if a[r][col] % 2 == 1:
                piv = r
                break
        if piv is None:
            return None
        if piv != col:
            a[col], a[piv] = a[piv], a[col]
        inv = pow(a[col][col] % 256, -1, 256)
        a[col] = [(x * inv) % 256 for x in a[col]]
        for r in range(k):
            if r != col and a[r][col] % 256:
                fac = a[r][col] % 256
                a[r] = [(a[r][c] - fac * a[col][c]) % 256 for c in range(2 * k)]
    return [[a[i][k + j] % 256 for j in range(k)] for i in range(k)]


def hill_bytes_decrypt(data: bytes, matrix_inv: Sequence[Sequence[int]]) -> bytes:
    """Decrypt byte-block Hill cipher given the inverse matrix (row convention p=C@N)."""
    import numpy as np
    k = len(matrix_inv)
    nb = len(data) // k
    C = np.frombuffer(data[: nb * k], dtype=np.uint8).reshape(nb, k).astype(np.int64)
    N = np.array(matrix_inv, dtype=np.int64) % 256
    return ((C @ N) % 256).astype(np.uint8).tobytes()


def hill_bytes_crack(
    data_or_text: str,
    hint: str = "",
    max_k: int = 8,
    time_limit: float = 18.0,
    extra_cribs: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Crack a Hill cipher over UTF-8 byte blocks mod 256 with unknown key matrix.

    The prompt description ("明文按 UTF-8 转为整数列表") means C = A @ P mod 256
    over k-byte blocks.  We use known-plaintext cribs derived from the Chinese
    question text: any substring likely repeated in the decrypted document gives
    k plaintext blocks, uniquely recovering the inverse matrix N; the candidate
    is accepted only if the whole decrypted payload is valid UTF-8 text.

    Returns dict: {"method":"hill_bytes","block_size":k,"plaintext":..., "crib":...,
                   "key_inv": matrix, ...} or {"error": ...}.
    """
    import base64 as _b64
    import time as _time
    t0 = _time.time()
    try:
        import numpy as np
    except Exception as exc:
        return {"method": "hill_bytes", "error": f"numpy unavailable: {exc}"}

    s = str(data_or_text or "").strip()
    m = re.search(r"密文[：:]\s*([A-Za-z0-9+/=\s_-]+)", s)
    if m:
        s = m.group(1)
    elif len(s) > 400:
        toks = re.findall(r"[A-Za-z0-9+/=_-]{24,}", s)
        s = max(toks, key=len) if toks else s
    s = re.sub(r"\s+", "", s)
    raw: Optional[bytes] = None
    # Hex first (a hex token is also a valid-looking Base64 string).
    if re.fullmatch(r"[0-9a-fA-F]+", s) and len(s) % 2 == 0 and len(s) >= 32:
        try:
            raw = bytes.fromhex(s)
        except Exception:
            raw = None
    if raw is None and re.fullmatch(r"[A-Za-z0-9+/=_-]+", s) and len(s) >= 16:
        try:
            t = s.replace("-", "+").replace("_", "/")
            t += "=" * ((4 - len(t) % 4) % 4)
            raw = _b64.b64decode(t)
        except Exception:
            raw = None
    if raw is None:
        raw = s.encode("utf-8", "ignore")
    N = len(raw)
    if N < 16:
        return {"method": "hill_bytes", "error": "ciphertext too short"}

    # Prefer the compiled C++ helper (debug-agent/tools/crypto_cli.exe) when
    # available; it runs the same crib attack at native speed and falls back
    # to the pure-Python/numpy implementation below only on failure.
    try:
        import subprocess as _sp
        from pathlib import Path as _Path
        helper = _Path(__file__).resolve().parents[2] / "tools" / "crypto_cli.exe"
        if helper.is_file():
            payload = (s + "\n" + str(hint or "")).encode("utf-8", "ignore")
            proc = _sp.run(
                [str(helper), "hill-bytes", str(max(2, min(16, int(max_k))))],
                input=payload,
                capture_output=True,
                timeout=max(3.0, min(20.0, float(time_limit))),
            )
            out = proc.stdout or b""
            if proc.returncode == 0 and out.startswith(b"OK\n"):
                parts = out.split(b"\n", 6)
                if len(parts) == 7:
                    k_cpp = int(parts[1])
                    txt_cpp = parts[6].decode("utf-8", "strict")
                    return {
                        "method": "hill_bytes",
                        "engine": "cpp",
                        "block_size": k_cpp,
                        "plaintext": txt_cpp,
                        "crib": parts[4].decode("utf-8", "replace"),
                        "alignment": int(parts[2]),
                        "offset": int(parts[3]),
                        "chinese_chars": int(parts[5]),
                    }
    except Exception:
        pass

    h = str(hint or "")
    if "问题：" in h:
        q = h.rsplit("问题：", 1)[-1]
    elif "问题:" in h:
        q = h.rsplit("问题:", 1)[-1]
    else:
        q = h
    runs = [r for r in re.findall(r"[\u4e00-\u9fff]{2,}", q)]
    if extra_cribs:
        runs = list(extra_cribs) + runs
    if not runs:
        # English question fallback: use 4+ letter words as crib seeds.
        runs = re.findall(r"[A-Za-z]{4,}", q)

    ks = [k for k in range(2, max_k + 1) if N % k == 0]
    # Smaller / more common matrix sizes first, but try all divisors <= max_k.
    ks.sort(key=lambda k: (0 if k == 4 else 1 if k == 2 else 2, k))
    log: List[Dict[str, Any]] = []
    for k in ks:
        if _time.time() - t0 > time_limit:
            break
        nb = N // k
        C = np.frombuffer(raw, dtype=np.uint8).reshape(nb, k).astype(np.int64)
        inv_windows: List[Tuple[int, Any]] = []
        for j in range(0, nb - k + 1):
            inv = _mod_inv_matrix256(C[j:j + k].tolist())
            if inv is not None:
                inv_windows.append((j, np.array(inv, dtype=np.int64)))
        if not inv_windows:
            log.append({"k": k, "error": "no invertible ciphertext windows"})
            continue
        # Build crib phrases of sufficient byte length for k full blocks.
        lmin = max(2, (k * k + 2) // 3)
        lmax = lmin + 6
        phrases: List[str] = []
        seen = set()
        for run in runs:
            L = len(run)
            if L < lmin:
                continue
            for l in range(lmin, min(L, lmax) + 1):
                for i in range(0, L - l + 1):
                    ph = run[i:i + l]
                    if ph not in seen:
                        seen.add(ph)
                        phrases.append(ph)
        if extra_cribs:
            for ph in extra_cribs:
                if ph not in seen:
                    seen.add(ph)
                    phrases.append(ph)
        # Expand short question phrases with common adjacent Chinese chars so
        # there are enough full blocks even under unlucky block alignment.
        exts = ["的", "了", "有", "已", "，", "。", "、", "；", "：", "？", "的行李", "已经", "共有", "共", "为", "在", "是", "和", "及", " "]
        pres = ["的", "了", "已", "共", "有", "，", "。", "、", " ", "（"]
        base_n = len(phrases)
        for ph0 in list(phrases[:base_n]):
            for e in exts:
                cand = ph0 + e
                if cand not in seen:
                    seen.add(cand)
                    phrases.append(cand)
            for p in pres:
                cand = p + ph0
                if cand not in seen:
                    seen.add(cand)
                    phrases.append(cand)
        # Try shorter phrases first (more likely to be common wording), cap.
        phrases.sort(key=lambda x: (len(x), x))
        phrases = phrases[:900]
        hit = None
        for ph in phrases:
            if _time.time() - t0 > time_limit:
                break
            pb = ph.encode("utf-8")
            for a in range(k):
                pblocks = []
                pos = a
                while pos + k <= len(pb):
                    pblocks.append(pb[pos:pos + k])
                    pos += k
                M = len(pblocks)
                if M < k:
                    continue
                p_arr = np.array([list(x) for x in pblocks], dtype=np.int64)
                tried = 0
                for off in range(0, M - k + 1):
                    P_list = [list(pblocks[off + i]) for i in range(k)]
                    if _mod_inv_matrix256(P_list) is None:
                        continue
                    P = np.array(P_list, dtype=np.int64)
                    tried += 1
                    for j, invC in inv_windows:
                        base = j - off
                        if base < 0 or base + M > nb:
                            continue
                        Nmat = (invC @ P) % 256
                        dec_block = (C[base:base + M] @ Nmat) % 256
                        if not np.array_equal(dec_block, p_arr):
                            continue
                        out = ((C @ Nmat) % 256).astype(np.uint8).tobytes()
                        try:
                            txt = out.decode("utf-8")
                        except Exception:
                            continue
                        cn = sum(1 for ch in txt if "\u4e00" <= ch <= "\u9fff")
                        printable = sum(1 for ch in txt if ch.isprintable() or ch in "\r\n\t") / max(1, len(txt))
                        if cn >= 5 or (printable >= 0.95 and len(txt) >= 10):
                            hit = {
                                "method": "hill_bytes",
                                "block_size": k,
                                "plaintext": txt,
                                "crib": ph,
                                "alignment": a,
                                "offset": off,
                                "key_inv": Nmat.tolist(),
                                "chinese_chars": cn,
                                "log": log,
                            }
                            return hit
                    if tried >= 4:
                        break
            if hit:
                break
        log.append({"k": k, "inv_windows": len(inv_windows), "phrases": len(phrases), "hit": False})
    return {
        "method": "hill_bytes",
        "error": "no crib produced valid UTF-8 plaintext",
        "cipher_bytes": N,
        "tried": log,
        "advice": "Pass extra_cribs=[...] with likely plaintext phrases (6-10 Chinese chars) or try smaller k.",
    }