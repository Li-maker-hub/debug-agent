"""Lazy loader for compressed English n-gram/word statistics.

The compressed archive ``ngrams.bin.gz`` is only opened on the first call to
``load_ngram_data`` (i.e. the first scoring/dictionary lookup), keeping import
of the cipher solver fast and memory-free until the data is actually needed.
"""

from __future__ import annotations

import gzip
import struct
from pathlib import Path
from typing import Optional, Tuple

DATA_PATH = Path(__file__).with_name("ngrams.bin.gz")
_CACHE: Optional[Tuple[str, str, str]] = None


def load_ngram_data(path: Optional[Path] = None) -> Tuple[str, str, str]:
    """Return ``(QUAD_DATA, TRI_DATA, WORD_DATA)``, decompressing once."""
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    src = Path(path) if path is not None else DATA_PATH
    with gzip.open(src, "rb") as fh:
        raw = fh.read()
    if raw[:4] != b"NGR1" or len(raw) < 16:
        raise ValueError(f"invalid n-gram archive: {src}")
    q_len, t_len, w_len = struct.unpack(">III", raw[4:16])
    offset = 16
    end = offset + q_len + t_len + w_len
    if end != len(raw):
        raise ValueError(
            f"corrupt n-gram archive: expected {end} bytes, got {len(raw)}"
        )
    quad = raw[offset:offset + q_len].decode("utf-8")
    offset += q_len
    tri = raw[offset:offset + t_len].decode("utf-8")
    offset += t_len
    word = raw[offset:offset + w_len].decode("utf-8")
    _CACHE = (quad, tri, word)
    return _CACHE


def get_quad_data() -> str:
    return load_ngram_data()[0]


def get_tri_data() -> str:
    return load_ngram_data()[1]


def get_word_data() -> str:
    return load_ngram_data()[2]