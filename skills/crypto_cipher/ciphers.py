"""Reusable helpers for cryptography / encoding / password puzzle tasks.

Imported automatically inside run_python (the agent adds this directory to
PYTHONPATH). Only standard library is required; optional libraries
(sympy, pycryptodome, cryptography, pypdf, pyzipper) are used when present.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import gzip
import hashlib
import html
import io
import itertools
import math
import os
import re
import string
import urllib.parse
import zipfile
import zlib
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

ALPHABET = string.ascii_uppercase
COMMON_CHARS = set(" etaoinshrdlucmfwypvbgkqjxzETAOINSHRDLUCMFWYPVBGKQJXZ0123456789.,;:!?'\"-_()[]{}<>/@#$%^&*+=|\\~`\n\r\t")


def to_bytes(data: Any) -> bytes:
    if isinstance(data, bytes):
        return data
    if isinstance(data, bytearray):
        return bytes(data)
    return str(data).encode("utf-8", "replace")


def to_text(data: Any) -> str:
    if isinstance(data, str):
        return data
    try:
        return to_bytes(data).decode("utf-8")
    except Exception:
        return to_bytes(data).decode("latin1", "replace")


def printable_score(data: Any) -> float:
    """Heuristic: higher is more likely readable plaintext (English/Chinese)."""
    b = to_bytes(data)
    if not b:
        return -1e9
    n = len(b)
    good = sum(1 for x in b if 32 <= x < 127 or x in (9, 10, 13))
    if good / n < 0.85:
        return (good / n) * 3.0 - 5.0
    try:
        s = b.decode("utf-8")
    except Exception:
        s = b.decode("latin1", "replace")
    s2 = s.strip()
    lower = sum(1 for ch in s if ch.islower()) / n
    upper = sum(1 for ch in s if ch.isupper()) / n
    digits = sum(1 for ch in s if ch.isdigit()) / n
    spaces = sum(1 for ch in s if ch in " \n\t") / n
    letters = sum(1 for ch in s if ch.isalpha()) / n
    common_letters = sum(1 for ch in s.lower() if ch in "etaoinshrdlucmfwypvbgkqjxz") / n
    cjk = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff") / n
    low = " " + s.lower() + " "
    words = (" the ", " and ", " of ", " to ", " in ", " is ", " for ", " you ", " that ", " it ", " with ", " this ", " or ", " hello ", " world ", " flag ", " secret ", " password ", " answer ")
    hits = sum(low.count(w) for w in words)
    score = 3.0 + lower * 2.0 + letters * 1.5 + common_letters * 1.0 + min(spaces * 4.0, 1.5) + min(hits, 5) * 0.4
    if spaces > 0:
        score += 0.3
    if len(s2) >= 8 and spaces == 0 and re.fullmatch(r"[A-Za-z0-9+/=_-]+", s2) and (upper > 0.1 or digits > 0.05):
        score -= 1.5
    if s2.endswith("="):
        score -= 0.7
    score += cjk * 2.0
    return score + len(set(s)) / max(1, n) * 0.5


def caesar(text: str, shift: int) -> str:
    out = []
    for ch in text:
        if "a" <= ch <= "z":
            out.append(chr((ord(ch) - 97 + shift) % 26 + 97))
        elif "A" <= ch <= "Z":
            out.append(chr((ord(ch) - 65 + shift) % 26 + 65))
        else:
            out.append(ch)
    return "".join(out)


def caesar_bruteforce(text: str) -> List[Tuple[int, str]]:
    res = [(s, caesar(text, s)) for s in range(26)]
    res.sort(key=lambda kv: language_score(kv[1]), reverse=True)
    return res


def atbash(text: str) -> str:
    out = []
    for ch in text:
        if "a" <= ch <= "z":
            out.append(chr(122 - (ord(ch) - 97)))
        elif "A" <= ch <= "Z":
            out.append(chr(90 - (ord(ch) - 65)))
        else:
            out.append(ch)
    return "".join(out)


def rot13(text: str) -> str:
    return codecs.decode(text, "rot_13")


def vigenere(text: str, key: str, decrypt: bool = False) -> str:
    key_vals = [ord(c.upper()) - 65 for c in key if c.isalpha()]
    if not key_vals:
        return text
    out = []
    j = 0
    for ch in text:
        if "a" <= ch <= "z":
            k = key_vals[j % len(key_vals)]
            v = ord(ch) - 97
            out.append(chr((v - k if decrypt else v + k) % 26 + 97))
            j += 1
        elif "A" <= ch <= "Z":
            k = key_vals[j % len(key_vals)]
            v = ord(ch) - 65
            out.append(chr((v - k if decrypt else v + k) % 26 + 65))
            j += 1
        else:
            out.append(ch)
    return "".join(out)


def vigenere_decrypt(text: str, key: str) -> str:
    return vigenere(text, key, decrypt=True)


def rail_fence_encrypt(text: str, rails: int) -> str:
    if rails <= 1:
        return text
    rows = [[] for _ in range(rails)]
    r, step = 0, 1
    for ch in text:
        rows[r].append(ch)
        if r == 0:
            step = 1
        elif r == rails - 1:
            step = -1
        r += step
    return "".join("".join(row) for row in rows)


def rail_fence_decrypt(text: str, rails: int) -> str:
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
    for r in pattern:
        out.append(rows[r][ptr[r]])
        ptr[r] += 1
    return "".join(out)


MORSE = {
    ".-": "A", "-...": "B", "-.-.": "C", "-..": "D", ".": "E", "..-.": "F",
    "--.": "G", "....": "H", "..": "I", ".---": "J", "-.-": "K", ".-..": "L",
    "--": "M", "-.": "N", "---": "O", ".--.": "P", "--.-": "Q", ".-.": "R",
    "...": "S", "-": "T", "..-": "U", "...-": "V", ".--": "W", "-..-": "X",
    "-.--": "Y", "--..": "Z", "-----": "0", ".----": "1", "..---": "2",
    "...--": "3", "....-": "4", ".....": "5", "-....": "6", "--...": "7",
    "---..": "8", "----.": "9", ".-.-.-": ".", "--..--": ",", "..--..": "?",
    "-..-.": "/", "-....-": "-", "-.--.": "(", "-.--.-": ")", ".----.": "'",
    ".-..-.": '"', "---...": ":", "-.-.-.": ";", "-...-": "=", ".-.-.": "+",
    "-.-.--": "!", "..--.-": "_", "...-..-": "$", ".--.-.": "@", ".-...": "&",
}


def morse_decode(text: str) -> str:
    t = text.replace("/", " / ").replace("|", " / ")
    words = []
    for chunk in t.split(" / "):
        tokens = chunk.strip().split()
        letters = []
        for tok in tokens:
            if tok == "/":
                letters.append(" ")
            else:
                letters.append(MORSE.get(tok, "?"))
        words.append("".join(letters))
    out = " ".join(w for w in words if w != "")
    # If no slash separators, tokens above already become letters with ? for
    # spaces; acceptable heuristic.
    return out.replace("  ", " ")


def bacon_decode(text: str) -> str:
    letters = "".join(ch.upper() for ch in text if ch.upper() in ("A", "B"))
    out = []
    for i in range(0, len(letters) - 4, 5):
        code = letters[i:i + 5]
        idx = int(code.replace("A", "0").replace("B", "1"), 2)
        if idx < 26:
            out.append(chr(65 + idx))
    return "".join(out)


def xor_bytes(data: bytes, key: bytes) -> bytes:
    if not key:
        return data
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))


def single_byte_xor_bruteforce(data: Any, top: int = 10) -> List[Dict[str, Any]]:
    b = to_bytes(data)
    res = []
    for k in range(256):
        dec = bytes(x ^ k for x in b)
        res.append({"key": k, "score": language_score(dec), "text": dec.decode("latin1", "replace"), "raw": dec})
    res.sort(key=lambda x: x["score"], reverse=True)
    return res[:top]


def _hamming(a: bytes, b: bytes) -> int:
    return sum(bin(x ^ y).count("1") for x, y in zip(a, b))


def xor_break_repeating(data: Any, max_keylen: int = 16, top: int = 5) -> List[Dict[str, Any]]:
    b = to_bytes(data)
    if len(b) < 2:
        return []
    best_lengths = []
    for L in range(1, min(max_keylen, max(1, len(b) // 2)) + 1):
        blocks = [b[i:i + L] for i in range(0, min(len(b), L * 8), L) if len(b[i:i + L]) == L]
        if len(blocks) < 2:
            continue
        dists = [_hamming(blocks[i], blocks[i + 1]) / L for i in range(len(blocks) - 1)]
        best_lengths.append((sum(dists) / len(dists), L))
    best_lengths.sort()
    out = []
    for _, L in best_lengths[: max(2, top)]:
        key = bytearray()
        for pos in range(L):
            col = bytes(b[i] for i in range(pos, len(b), L))
            best = max(range(256), key=lambda k: language_score(bytes(x ^ k for x in col)))
            key.append(best)
        dec = xor_bytes(b, bytes(key))
        out.append({"key": bytes(key), "score": language_score(dec), "text": dec.decode("latin1", "replace")})
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:top]


def _b64_try(s: str, altchars: Optional[bytes] = None) -> Optional[bytes]:
    t = re.sub(r"\s+", "", s)
    t += "=" * ((4 - len(t) % 4) % 4)
    try:
        return base64.b64decode(t, altchars=altchars, validate=False)
    except Exception:
        return None


def try_decodings(text: str, max_depth: int = 3, top: int = 40) -> List[Dict[str, Any]]:
    """Recursively try common text encodings and rank readable results."""
    seen = set()
    results = []
    stack = [(str(text), "raw", 0)]
    while stack and len(seen) < 500:
        cur, path, depth = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        results.append({"path": path, "score": language_score(cur), "text": cur})
        if depth >= max_depth:
            continue
        nxt: List[Tuple[str, str]] = []
        # Base64 / urlsafe
        for label, alt in (("b64", None), ("b64url", b"-_")):
            d = _b64_try(cur, alt)
            if d is not None and len(d) >= 2:
                try:
                    s2 = d.decode("utf-8")
                    if all(32 <= ord(c) < 127 or c in "\r\n\t" for c in s2) and s2 != cur:
                        nxt.append((s2, f"{path}>{label}"))
                except Exception:
                    pass
        # Base32
        try:
            t = re.sub(r"\s+", "", cur).upper()
            t += "=" * ((8 - len(t) % 8) % 8)
            d = base64.b32decode(t, casefold=True)
            s2 = d.decode("utf-8")
            if s2 != cur:
                nxt.append((s2, f"{path}>b32"))
        except Exception:
            pass
        # Hex
        compact = re.sub(r"\s+", "", cur)
        hex_body = compact[2:] if compact.lower().startswith("0x") else compact
        if re.fullmatch(r"(?:[0-9a-fA-F]{2}){2,}", hex_body or ""):
            try:
                d = bytes.fromhex(hex_body)
                nxt.append((d.decode("utf-8"), f"{path}>hex"))
            except Exception:
                pass
        # Binary groups: 01001000 01101001
        bits = re.sub(r"[\s,]+", "", cur)
        if len(bits) >= 16 and len(bits) % 8 == 0 and set(bits) <= {"0", "1"}:
            try:
                nxt.append((bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)).decode("utf-8"), f"{path}>binary"))
            except Exception:
                pass
        # Decimal byte groups: 72 101 108 108 111
        nums = re.findall(r"\d+", cur)
        if len(nums) >= 3 and len(re.sub(r"[\s,;:\[\]]+", "", cur)) == sum(len(x) for x in nums):
            if all(0 <= int(x) <= 255 for x in nums):
                try:
                    nxt.append((bytes(int(x) for x in nums).decode("utf-8"), f"{path}>decimal"))
                except Exception:
                    pass
        # Base85 / Ascii85
        try:
            raw85 = cur.encode("ascii")
            for label, fn in (("b85", base64.b85decode), ("a85", base64.a85decode)):
                try:
                    s2 = fn(raw85).decode("utf-8")
                    if s2 != cur and all(32 <= ord(c) < 127 or c in "\r\n\t" for c in s2):
                        nxt.append((s2, f"{path}>{label}"))
                except Exception:
                    pass
        except Exception:
            pass
        # Escape sequences (\\x41, \\u4e2d, \\n ...)
        if "\\" in cur:
            try:
                s2 = codecs.decode(cur.encode("latin1", "ignore"), "unicode_escape")
                if s2 != cur:
                    nxt.append((s2, f"{path}>escapes"))
            except Exception:
                pass
        # URL / HTML escapes
        try:
            u = urllib.parse.unquote(cur)
            if u != cur:
                nxt.append((u, f"{path}>url"))
        except Exception:
            pass
        h = html.unescape(cur)
        if h != cur:
            nxt.append((h, f"{path}>html"))
        # ROT13 / Atbash / reverse
        if any(c.isalpha() for c in cur):
            nxt.append((rot13(cur), f"{path}>rot13"))
            nxt.append((atbash(cur), f"{path}>atbash"))
        nxt.append((cur[::-1], f"{path}>reverse"))
        # zlib/gzip-looking bytes from latin1
        try:
            b = cur.encode("latin1")
            if b[:2] == b"\x1f\x8b":
                nxt.append((gzip.decompress(b).decode("utf-8", "replace"), f"{path}>gunzip"))
            elif b[:1] == b"\x78":
                nxt.append((zlib.decompress(b).decode("utf-8", "replace"), f"{path}>zlib"))
        except Exception:
            pass
        for s2, p2 in nxt:
            if s2 not in seen and len(s2) < 200000:
                stack.append((s2, p2, depth + 1))
    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:top]


# ---------------------------------------------------------------------------
# Classical ciphers beyond Caesar: affine, Vigenere (key recovery), columnar
# ---------------------------------------------------------------------------
ENGLISH_FREQ = [
    0.08167, 0.01492, 0.02782, 0.04253, 0.12702, 0.02228, 0.02015,
    0.06094, 0.06966, 0.00153, 0.00772, 0.04025, 0.02406, 0.06749,
    0.07507, 0.01929, 0.00095, 0.05987, 0.06327, 0.09056, 0.02758,
    0.00978, 0.02360, 0.00150, 0.01974, 0.00074,
]

COMMON_TRIGRAMS = set("""
the and ing her hat his tha ere for ent ion ter was you ith ver all wit thi tio eth men est ers ati oth les ive
are een ine per und ant art oul ove igh not but can had has him one our out day get use man new now old see two way
who boy did its let put say she too een ear rea ead adi dis isc sco cov ove ver ere red fle leo eat ato ton onc nce cea
ean ndh dho hol old ldt dth heb ebr bri rid idg dge age ger ges ess son ion ons con com pro pre per
""".split())
COMMON_TRIGRAMS = {t for t in COMMON_TRIGRAMS if len(t) == 3}


def ngram_score(text: str) -> float:
    """Approximate English-likeness for transposition/substitution ranking."""
    s = re.sub(r"[^a-z]", "", str(text).lower())
    if len(s) < 3:
        return 0.0
    hits = sum(1 for i in range(len(s) - 2) if s[i:i + 3] in COMMON_TRIGRAMS)
    repeated = len(s) - len(set(s))
    return hits / (len(s) - 2) * 6.0 + min(repeated, 10) * 0.02


def language_score(data: Any) -> float:
    return printable_score(data) + ngram_score(to_text(data))


def affine_decrypt(text: str, a: int, b: int) -> str:
    a %= 26
    b %= 26
    if math.gcd(a, 26) != 1:
        return text
    a_inv = pow(a, -1, 26)
    out = []
    for ch in text:
        if "a" <= ch <= "z":
            out.append(chr((a_inv * (ord(ch) - 97 - b)) % 26 + 97))
        elif "A" <= ch <= "Z":
            out.append(chr((a_inv * (ord(ch) - 65 - b)) % 26 + 65))
        else:
            out.append(ch)
    return "".join(out)


def affine_bruteforce(text: str, top: int = 20) -> List[Dict[str, Any]]:
    res = []
    for a in range(1, 26):
        if math.gcd(a, 26) != 1:
            continue
        for b in range(26):
            dec = affine_decrypt(text, a, b)
            res.append({"a": a, "b": b, "score": language_score(dec), "text": dec})
    res.sort(key=lambda x: x["score"], reverse=True)
    return res[:top]


def index_of_coincidence(text: str) -> float:
    letters = [c.upper() for c in text if "a" <= c.lower() <= "z"]
    n = len(letters)
    if n < 2:
        return 0.0
    counts: Dict[str, int] = {}
    for ch in letters:
        counts[ch] = counts.get(ch, 0) + 1
    return sum(v * (v - 1) for v in counts.values()) / (n * (n - 1))


def _chi_square_vals(vals: List[int]) -> float:
    n = len(vals)
    if not n:
        return 1e9
    counts = [0] * 26
    for v in vals:
        counts[v % 26] += 1
    return sum(((counts[i] - n * ENGLISH_FREQ[i]) ** 2) / max(1e-9, n * ENGLISH_FREQ[i]) for i in range(26))


def vigenere_break(text: str, max_keylen: int = 12, top: int = 5) -> List[Dict[str, Any]]:
    """Recover a Vigenere key using per-column chi-square + readability ranking."""
    letters = [ord(c.upper()) - 65 for c in text if c.isascii() and c.isalpha()]
    if len(letters) < 12:
        return []
    max_len = max(2, min(int(max_keylen), len(letters) // 2))
    cands: List[Dict[str, Any]] = []
    seen_keys = set()
    for L in range(2, max_len + 1):
        columns = [letters[i::L] for i in range(L)]
        key_chars = []
        chi_total = 0.0
        ics = []
        for col in columns:
            if len(col) < 2:
                continue
            ics.append(index_of_coincidence("".join(chr(65 + x) for x in col)))
            best_k, best_chi = 0, 1e18
            for k in range(26):
                shifted = [(x - k) % 26 for x in col]
                chi = _chi_square_vals(shifted)
                if chi < best_chi:
                    best_chi, best_k = chi, k
            key_chars.append(chr(65 + best_k))
            chi_total += best_chi
        key = "".join(key_chars)
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)
        dec = vigenere_decrypt(text, key)
        cands.append({
            "key": key, "length": L, "chi": round(chi_total, 2),
            "avg_ic": round(sum(ics) / max(1, len(ics)), 4),
            "score": language_score(dec), "text": dec,
        })
    cands.sort(key=lambda x: x["score"], reverse=True)
    return cands[:top]


def _columnar_with_order(text: str, order: Iterable[int]) -> str:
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


def columnar_decrypt(text: str, key: str) -> str:
    """Standard columnar transposition: columns read in sorted key order."""
    n = len(key)
    if n <= 1:
        return text
    order = sorted(range(n), key=lambda i: (key[i].lower(), i))
    return _columnar_with_order(text, order)


def columnar_bruteforce(text: str, max_cols: int = 7, top: int = 5) -> List[Dict[str, Any]]:
    """Try all column read-out orders for small column counts."""
    best: List[Dict[str, Any]] = []
    max_cols = max(2, min(int(max_cols), 8))
    for n in range(2, max_cols + 1):
        if len(text) // n < 2:
            continue
        for perm in itertools.permutations(range(n)):
            dec = _columnar_with_order(text, perm)
            sc = language_score(dec)
            best.append({"cols": list(perm), "score": sc, "text": dec})
            best.sort(key=lambda x: x["score"], reverse=True)
            if len(best) > 80:
                best = best[:60]
    best = best[:top]
    # Drop near-duplicates of the same decoded text.
    out, seen = [], set()
    for item in best:
        if item["text"] in seen:
            continue
        seen.add(item["text"])
        out.append(item)
    return out[:top]


# ---------------------------------------------------------------------------
# RSA extra attacks
# ---------------------------------------------------------------------------
def rsa_small_e(n: int, e: int, c: int, max_k: int = 2000) -> Dict[str, Any]:
    """Try exact e-th root of c + k*n (small message, small e)."""
    n, e, c = int(n), int(e), int(c)
    if e <= 1:
        return {"error": "e must be > 1"}
    try:
        from sympy import integer_nthroot  # type: ignore
    except Exception:
        integer_nthroot = None  # type: ignore
    for k in range(max(1, int(max_k))):
        val = c + k * n
        if integer_nthroot is not None:
            root, exact = integer_nthroot(val, e)
        else:
            root = int(round(val ** (1.0 / e)))
            exact = root ** e == val
        if exact and pow(root, e, n) == c % n:
            raw = int_to_bytes(root)
            return {
                "k": k, "message_int": root, "plaintext_bytes": raw,
                "plaintext": raw.decode("utf-8", "replace"),
            }
    return {"error": "no exact e-th root found", "tried_k": max_k}


def _egcd(a: int, b: int) -> Tuple[int, int, int]:
    if b == 0:
        return a, 1, 0
    g, x1, y1 = _egcd(b, a % b)
    return g, y1, x1 - (a // b) * y1


def rsa_common_modulus(n: int, e1: int, c1: int, e2: int, c2: int) -> Dict[str, Any]:
    """Recover m when the same modulus n is used with two exponents."""
    n = int(n)
    g, x, y = _egcd(int(e1), int(e2))
    if g != 1:
        return {"error": f"gcd(e1,e2)={g} != 1"}
    try:
        p1 = pow(int(c1), x, n) if x >= 0 else pow(pow(int(c1), -1, n), -x, n)
        p2 = pow(int(c2), y, n) if y >= 0 else pow(pow(int(c2), -1, n), -y, n)
        m = (p1 * p2) % n
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}
    raw = int_to_bytes(m)
    return {"message_int": m, "plaintext_bytes": raw, "plaintext": raw.decode("utf-8", "replace")}


# ---------------------------------------------------------------------------
# File / steganography helpers
# ---------------------------------------------------------------------------
_MAGIC = [
    (b"%PDF", "pdf"), (b"PK\x03\x04", "zip/docx/xlsx"), (b"\x1f\x8b", "gzip"),
    (b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpeg"), (b"GIF8", "gif"),
    (b"7z\xbc\xaf\x27\x1c", "7z"), (b"Rar!", "rar"), (b"\x7fELF", "elf"),
    (b"MZ", "exe/dll"), (b"{\\rtf", "rtf"), (b"\xd0\xcf\x11\xe0", "ole/doc/xls/ppt"),
    (b"wOFF", "woff"), (b"RIFF", "riff/wav/webp"), (b"OggS", "ogg"),
]


def file_magic(path_or_bytes: Any) -> str:
    if isinstance(path_or_bytes, (bytes, bytearray)):
        head = bytes(path_or_bytes[:32])
    else:
        with open(str(path_or_bytes), "rb") as fh:
            head = fh.read(32)
    for sig, name in _MAGIC:
        if head.startswith(sig):
            return name
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "mp4/mov"
    return f"unknown (hex={head[:12].hex()})"


def strings_from_file(path: str, min_len: int = 4, limit: int = 200) -> List[str]:
    with open(path, "rb") as fh:
        data = fh.read()
    found = re.findall(rb"[\x20-\x7e]{%d,}" % max(1, int(min_len)), data)
    out = [x.decode("ascii", "replace") for x in found]
    return out[:limit]


def extract_embedded_zip(path: str, out_dir: str = "extracted") -> Dict[str, Any]:
    """Find ZIP headers (including appended/trailing archives), save them and extract files."""
    with open(path, "rb") as fh:
        data = fh.read()
    import os
    os.makedirs(out_dir, exist_ok=True)
    extracted: List[str] = []
    saved_zips: List[str] = []
    entries: List[str] = []
    encrypted = False
    scanned = 0
    start = 0
    while scanned < 300:
        idx = data.find(b"PK\x03\x04", start)
        if idx < 0:
            break
        scanned += 1
        start = idx + 4
        tail = data[idx:]
        sub = os.path.join(out_dir, f"part_{idx}")
        try:
            zf = zipfile.ZipFile(io.BytesIO(tail))
            names = zf.namelist()
            entries.extend(names[:100])
            saved = os.path.join(out_dir, f"found_{idx}.zip")
            with open(saved, "wb") as out:
                out.write(tail)
            saved_zips.append(saved)
            os.makedirs(sub, exist_ok=True)
            for name in names:
                if name.endswith("/"):
                    continue
                safe = os.path.basename(name)
                if not safe:
                    continue
                target = os.path.join(sub, safe)
                try:
                    content = zf.read(name)
                except Exception:
                    encrypted = True
                    continue
                with open(target, "wb") as out:
                    out.write(content)
                extracted.append(target)
            if saved_zips and (extracted or encrypted):
                break
        except Exception:
            continue
    return {
        "count": len(extracted), "files": extracted[:100], "zips": saved_zips[:20],
        "entries": entries[:100], "encrypted": encrypted, "zip_headers_seen": scanned,
    }


def lsb_extract(path: str, channels: str = "rgb", max_bytes: int = 20000) -> Dict[str, Any]:
    """Extract raw LSB bits from PNG/BMP image channels (r, g, b or rgb)."""
    try:
        from PIL import Image  # type: ignore
    except Exception as exc:
        return {"error": f"PIL unavailable: {exc}"}
    im = Image.open(path).convert("RGB")
    data = im.tobytes()
    raw = bytearray()
    acc = 0
    nbits = 0
    max_bits = max_bytes * 8
    channels = channels.lower() or "rgb"
    for i in range(0, len(data), 3):
        for ci, cname in enumerate("rgb"):
            if cname not in channels:
                continue
            acc = (acc << 1) | (data[i + ci] & 1)
            nbits += 1
            if nbits == 8:
                raw.append(acc)
                acc = 0
                nbits = 0
                if len(raw) >= max_bytes:
                    break
        if len(raw) >= max_bytes:
            break
    b = bytes(raw)
    text = b.rstrip(b"\x00").decode("utf-8", "replace")
    return {"bytes": b, "text": text, "printable_score": printable_score(b.rstrip(b"\x00"))}


def pdf_text(path: str, max_pages: int = 5, password: str = "") -> str:
    """Extract text from a PDF, optionally decrypting with password."""
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception as exc:
        return f"ERROR: pypdf unavailable: {exc}"
    try:
        reader = PdfReader(path)
        if getattr(reader, "is_encrypted", False):
            if not password:
                decrypt = getattr(reader, "decrypt", None)
                if callable(decrypt):
                    try:
                        if not decrypt(""):
                            return "ERROR: PDF is encrypted; provide password=... or use pdf_unlock(path, candidates)"
                    except Exception:
                        return "ERROR: PDF is encrypted; provide password=... or use pdf_unlock(path, candidates)"
            else:
                decrypt = getattr(reader, "decrypt", None)
                if callable(decrypt) and not decrypt(password):
                    return "ERROR: incorrect PDF password."
        chunks = []
        for page in reader.pages[:max_pages]:
            chunks.append(page.extract_text() or "")
        return "\n".join(chunks)
    except Exception as exc:
        return f"ERROR: {type(exc).__name__}: {exc}"


def pdf_unlock(
    pdf_path: str,
    candidates: Iterable[Any],
    max_trials: int = 200000,
    max_pages: int = 200,
) -> Dict[str, Any]:
    """Find the PDF password from candidates and extract its text in one call."""
    pw = pdf_crack(pdf_path, candidates, max_trials=max_trials)
    if pw is None:
        return {"password": None, "text": "ERROR: PDF password not found in candidates"}
    text = pdf_text(pdf_path, max_pages=max_pages, password=pw)
    return {"password": pw, "text": text}


def exif_info(path: str) -> Dict[str, Any]:
    try:
        from PIL import Image, ExifTags  # type: ignore
        im = Image.open(path)
        exif = im.getexif()
        return {str(ExifTags.TAGS.get(k, k)): str(v)[:300] for k, v in exif.items()}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


def factorint(n: int) -> Dict[int, int]:
    """Factor an integer; uses sympy when available, else trial division."""
    try:
        from sympy import factorint as sp_factorint  # type: ignore
        return {int(k): int(v) for k, v in sp_factorint(int(n)).items()}
    except Exception:
        pass
    n = int(n)
    out: Dict[int, int] = {}
    d = 2
    while d * d <= n and d < 10_000_000:
        while n % d == 0:
            out[d] = out.get(d, 0) + 1
            n //= d
        d = 3 if d == 2 else d + 2
    if n > 1:
        out[n] = out.get(n, 0) + 1
    return out


def int_to_bytes(n: int, length: Optional[int] = None) -> bytes:
    if length is None:
        length = max(1, (int(n).bit_length() + 7) // 8)
    return int(n).to_bytes(length, "big")


def rsa_decrypt_small(n: int, e: int, c: int) -> Dict[str, Any]:
    factors = factorint(n)
    primes = []
    for p, mult in factors.items():
        primes.extend([p] * mult)
    if len(primes) < 2:
        return {"error": "unable to factor n", "factors": factors, "plaintext_bytes": None, "plaintext_int": None}
    p, q = primes[0], math.prod(primes[1:])
    phi = (p - 1) * (q - 1)
    try:
        d = pow(e, -1, phi)
    except ValueError:
        return {"error": f"e={e} not invertible mod phi (gcd != 1)", "factors": factors, "plaintext_bytes": None, "plaintext_int": None}
    m = pow(c, d, n)
    raw = int_to_bytes(m)
    return {
        "p": p, "q": q, "phi": phi, "d": d, "plaintext_int": m,
        "plaintext_bytes": raw, "plaintext": raw.decode("utf-8", "replace"),
        "factors": factors,
    }


def jwt_decode(token: str) -> Dict[str, Any]:
    parts = token.strip().split(".")
    out: Dict[str, Any] = {"parts": len(parts)}
    for name, idx in (("header", 0), ("payload", 1)):
        if len(parts) > idx:
            seg = parts[idx] + "=" * ((4 - len(parts[idx]) % 4) % 4)
            try:
                out[name] = base64.urlsafe_b64decode(seg).decode("utf-8", "replace")
            except Exception as exc:
                out[name] = f"ERROR: {exc}"
    return out


def aes_decrypt(data: Any, key: Any, iv: Optional[Any] = None, mode: str = "CBC", unpad: bool = True) -> List[bytes]:
    """Return candidate decryptions via pycryptodome or cryptography."""
    raw = to_bytes(data)
    kb = to_bytes(key)
    ivb = to_bytes(iv) if iv is not None else None
    out: List[bytes] = []
    try:
        from Crypto.Cipher import AES  # type: ignore
        mode_name = mode.upper()
        if mode_name == "CBC":
            cipher = AES.new(kb, AES.MODE_CBC, iv=ivb or b"\x00" * 16)
        elif mode_name == "ECB":
            cipher = AES.new(kb, AES.MODE_ECB)
        elif mode_name == "CTR":
            cipher = AES.new(kb, AES.MODE_CTR, nonce=b"", initial_value=int.from_bytes(ivb or b"\x00" * 16, "big"))
        elif mode_name == "CFB":
            cipher = AES.new(kb, AES.MODE_CFB, iv=ivb or b"\x00" * 16)
        elif mode_name == "OFB":
            cipher = AES.new(kb, AES.MODE_OFB, iv=ivb or b"\x00" * 16)
        else:
            cipher = AES.new(kb, AES.MODE_CBC, iv=ivb or b"\x00" * 16)
        dec = cipher.decrypt(raw)
        if unpad:
            pad = dec[-1] if dec else 0
            if 1 <= pad <= 16 and dec.endswith(bytes([pad]) * pad):
                dec = dec[:-pad]
        out.append(dec)
        return out
    except Exception:
        pass
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes  # type: ignore
        mode_name = mode.upper()
        if mode_name == "CBC":
            m = modes.CBC(ivb or b"\x00" * 16)
        elif mode_name == "ECB":
            m = modes.ECB()
        elif mode_name == "CTR":
            m = modes.CTR(ivb or b"\x00" * 16)
        else:
            m = modes.CBC(ivb or b"\x00" * 16)
        dec = Cipher(algorithms.AES(kb), m).decryptor()
        pts = dec.update(raw) + dec.finalize()
        if unpad:
            pad = pts[-1] if pts else 0
            if 1 <= pad <= 16 and pts.endswith(bytes([pad]) * pad):
                pts = pts[:-pad]
        out.append(pts)
    except Exception:
        pass
    return out


def zip_is_encrypted(zip_path: str) -> bool:
    try:
        with zipfile.ZipFile(zip_path) as zf:
            return any((info.flag_bits & 0x1) for info in zf.infolist() if not info.is_dir())
    except Exception:
        return False


def zip_test_password(zip_path: str, password: str) -> bool:
    """Test one password; each wrong candidate opens the archive only once.

    Plain ZipCrypto wrong-password errors are rejected immediately without
    reopening via pyzipper; pyzipper is used when zipfile cannot handle the
    archive format (WinZip AES / unsupported compression).  WinZip AES uses
    compress_type 99; zipfile.open() raises NotImplementedError for it, which
    must be routed to the pyzipper fallback instead of being mistaken for a
    wrong ZipCrypto password.
    """
    pw = password.encode("utf-8") if isinstance(password, str) else bytes(password)
    fallback_needed = False
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = [n for n in zf.namelist() if not n.endswith("/")]
            if not names:
                return False
            target = names[0]
            info = zf.getinfo(target)
            # An unencrypted archive accepts any pwd silently — reject it so
            # password cracking only reports real encrypted matches.
            if not (info.flag_bits & 0x1):
                return False
            if info.compress_type == 99 or (info.flag_bits & 0x40):
                # WinZip AES (or PKWARE strong encryption): stdlib zipfile
                # cannot open this entry; defer directly to pyzipper.
                fallback_needed = True
            else:
                try:
                    with zf.open(target, "r", pwd=pw) as fh:
                        fh.read(1)
                    return True
                except NotImplementedError:
                    # Unsupported compression/encryption method: try pyzipper.
                    fallback_needed = True
                except RuntimeError:
                    # Standard wrong-password signal: do not reopen with pyzipper.
                    return False
                except Exception:
                    fallback_needed = True
    except Exception:
        fallback_needed = True
    if not fallback_needed:
        return False
    try:
        import pyzipper  # type: ignore
        with pyzipper.AESZipFile(zip_path) as zf:
            names = [n for n in zf.namelist() if not n.endswith("/")]
            if not names:
                return False
            target = names[0]
            info = zf.getinfo(target)
            if not (info.flag_bits & 0x1):
                return False
            with zf.open(target, "r", pwd=pw) as fh:
                fh.read(1)
            return True
    except Exception:
        return False


def _as_candidates(candidates: Iterable[Any]) -> List[Any]:
    """Normalize password candidates: accept an iterable or a wordlist path.

    A string/Path pointing to an existing file is read line by line (stripped,
    blank lines skipped).  A plain string that is not a file is treated as one
    literal candidate instead of being iterated character by character.
    """
    if isinstance(candidates, (str, os.PathLike)):
        path = os.fspath(candidates)
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
                    return [line.strip() for line in fh if line.strip()]
            except OSError:
                return [path] if isinstance(candidates, str) else [str(candidates)]
        return [path] if isinstance(candidates, str) else [str(candidates)]
    if candidates is None:
        return []
    try:
        return list(candidates)
    except TypeError:
        return [str(candidates)]


def zip_crack(zip_path: str, candidates: Iterable[Any], max_trials: int = 200000) -> Optional[str]:
    """Crack a ZIP password.

    candidates may be a password list/iterable or the path to a wordlist file
    (one candidate per line).
    """
    for i, cand in enumerate(_as_candidates(candidates)):
        if i >= max_trials:
            break
        s = str(cand)
        try:
            if zip_test_password(zip_path, s):
                return s
        except Exception:
            continue
    return None


def pdf_crack(pdf_path: str, candidates: Iterable[Any], max_trials: int = 200000) -> Optional[str]:
    """Crack a PDF password from a candidate iterable or a wordlist file path."""
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception:
        return None
    for i, cand in enumerate(_as_candidates(candidates)):
        if i >= max_trials:
            break
        s = str(cand)
        try:
            reader = PdfReader(pdf_path)
            if not getattr(reader, "is_encrypted", False):
                return ""
            res = reader.decrypt(s)
            if res:
                return s
        except Exception:
            continue
    return None


def hash_string(text: Any, algo: str = "md5") -> str:
    h = hashlib.new(algo)
    h.update(to_bytes(text))
    return h.hexdigest()


def identify_hash(h: str) -> List[str]:
    t = re.sub(r"\s+", "", str(h))
    maps = {32: ["md5", "md4", "ntlm"], 40: ["sha1"], 56: ["sha224"], 64: ["sha256"], 96: ["sha384"], 128: ["sha512"], 16: ["mysql323"], 13: ["des"], 60: ["bcrypt"], 34: ["md5_crypt"]}
    return maps.get(len(t), [])


def hash_crack(target: str, candidates: Iterable[Any], algos: Optional[List[str]] = None, max_trials: int = 200000) -> Optional[Dict[str, str]]:
    """Crack target by grouping candidates per algorithm.

    candidates may be a password list/iterable or the path to a wordlist file.
    Running one algorithm across all candidates before moving to the next lets
    a likely first algorithm (e.g. md5 before md4/ntlm for a 32-hex target)
    return early without hashing every candidate under every algorithm.
    """
    target = target.strip().lower()
    if algos is None:
        algos = identify_hash(target) or ["md5", "sha1", "sha256", "sha512"]
    cand_list: List[str] = []
    for i, cand in enumerate(_as_candidates(candidates)):
        if i >= max_trials:
            break
        cand_list.append(str(cand))
    for algo in algos:
        for s in cand_list:
            try:
                if hash_string(s, algo).lower() == target:
                    return {"password": s, "algo": algo}
            except Exception:
                continue
    return None


def mutate_candidates(words: Iterable[str], years: Iterable[int] = ()) -> List[str]:
    """Common password mutation generator from clue words."""
    out: List[str] = []
    seen = set()

    def add(x: str) -> None:
        if x and x not in seen:
            seen.add(x)
            out.append(x)

    base = [str(w) for w in words if str(w).strip()]
    years = [str(y) for y in years]
    for w in base:
        variants = {w, w.lower(), w.upper(), w.capitalize(), w[::-1]}
        for v in list(variants):
            add(v)
            for suf in ("1", "12", "123", "1234", "!", "@", "#", "2024", "2025"):
                add(v + suf)
            for y in years:
                add(v + y)
                add(y + v)
            # l33t
            leet = v.translate(str.maketrans("aeiost", "431057"))
            add(leet)
            variants.add(leet)
        for v in variants:
            add(v + "!")
    for y in years:
        add(y)
    return out


# ---------------------------------------------------------------------------
# Classical cipher solver suite (quadgram scoring, Vigenere/autokey/rail/
# columnar/substitution/Playfair/Bifid/Polybius/keyboard). Re-exported here so
# `import ciphers as C` exposes everything.
# ---------------------------------------------------------------------------
try:
    from classical_solver import (  # type: ignore
        english_score, quick_score, caesar_candidates, affine_candidates,
        atbash_text, periodic_decrypt, periodic_break, vigenere_crack,
        beaufort_crack, gronsfeld_crack, porta_decrypt, porta_crack,
        autokey_decrypt, autokey_crack, rail_fence_decrypt_text,
        rail_fence_crack, columnar_decode_order, columnar_encrypt_key,
        columnar_decrypt_key, columnar_crack, substitution_decrypt_with_map,
        substitution_break, polybius_decode, bifid_decrypt, playfair_square,
        playfair_decrypt, playfair_crack, hill_decrypt, adfgx_decrypt,
        keyboard_shift_decrypt, keyboard_shift_crack, solve_classical,
        analyze_blob, hill_bytes_crack, hill_bytes_decrypt,
        verify_plaintext_candidate,
    )
except Exception as _exc:  # pragma: no cover
    import sys as _sys
    print(f"WARNING: classical_solver import failed: {_exc}", file=_sys.stderr)
