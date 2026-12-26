"""Document table helpers for PDF/CSV/XLSX deep analysis (T13).

Importable from run_python (skills/attachment_clues is on PYTHONPATH)::

    import doc_tables
    print(doc_tables.pdf_tables("downloads/report.pdf"))
    print(doc_tables.cross_summarize(["downloads/a.csv", "downloads/b.xlsx"], key="ID"))

Degrades gracefully when optional libraries are missing:
  * PDF tables: uses pdfplumber when installed, otherwise pypdf coordinate
    clustering, otherwise returns a clear plain-text-only notice.
  * XLSX: uses stdlib zipfile + xml.etree (no openpyxl/pandas needed).
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from xml.etree import ElementTree as ET


# ----------------------------------------------------------------------------
# CSV / XLSX loading
# ----------------------------------------------------------------------------
def _decode_text(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "big5", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "replace")


def load_csv(path: Any) -> List[Dict[str, Any]]:
    p = Path(str(path))
    text = _decode_text(p.read_bytes())
    sample = text[:20000]
    delimiter = "\t" if sample.count("\t") > sample.count(",") else ","
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delimiter) if any(str(c).strip() for c in r)]
    return [{"sheet": p.name, "rows": rows}]


def _col_index_from_ref(ref: str) -> int:
    m = re.match(r"([A-Z]+)", str(ref or "").upper())
    if not m:
        return 0
    col = 0
    for ch in m.group(1):
        col = col * 26 + (ord(ch) - 64)
    return max(0, col - 1)


def _xlsx_tables(raw: bytes, name: str) -> List[Dict[str, Any]]:
    zf = zipfile.ZipFile(io.BytesIO(raw))
    shared: List[str] = []
    try:
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root:
                texts = [t.text or "" for t in si.iter() if t.tag.endswith("}t") or t.tag == "t"]
                shared.append("".join(texts))
    except Exception:
        shared = []
    rels: Dict[str, str] = {}
    try:
        rel_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        for rel in rel_root:
            rid = rel.attrib.get("Id") or ""
            target = rel.attrib.get("Target") or ""
            if target.startswith("/"):
                target = target.lstrip("/")
            elif not target.startswith("xl/"):
                target = "xl/" + target
            rels[rid] = target
    except Exception:
        pass
    sheets: List[Tuple[str, str]] = []
    try:
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        for sh in wb.iter():
            if sh.tag.endswith("}sheet") or sh.tag == "sheet":
                sname = sh.attrib.get("name") or "Sheet"
                rid = next((v for k, v in sh.attrib.items() if k.endswith("}id") or k == "r:id"), "")
                target = rels.get(rid, "")
                if target and target in zf.namelist():
                    sheets.append((sname, target))
    except Exception:
        pass
    if not sheets:
        for n in sorted(n for n in zf.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)):
            sheets.append((n.rsplit("/", 1)[-1], n))
    out: List[Dict[str, Any]] = []
    for sname, path in sheets:
        try:
            root = ET.fromstring(zf.read(path))
        except Exception:
            continue
        rows: List[List[str]] = []
        for row in root.iter():
            if not (row.tag.endswith("}row") or row.tag == "row"):
                continue
            vals: Dict[int, str] = {}
            for c in row:
                if not (c.tag.endswith("}c") or c.tag == "c"):
                    continue
                col = _col_index_from_ref(c.attrib.get("r") or "")
                ctype = c.attrib.get("t") or ""
                v_el = None
                is_el = None
                for child in c:
                    if child.tag.endswith("}v") or child.tag == "v":
                        v_el = child
                    elif child.tag.endswith("}is") or child.tag == "is":
                        is_el = child
                val = ""
                if ctype == "s" and v_el is not None and v_el.text:
                    try:
                        val = shared[int(v_el.text)]
                    except Exception:
                        val = v_el.text or ""
                elif ctype == "inlineStr" and is_el is not None:
                    val = "".join(t.text or "" for t in is_el.iter() if t.tag.endswith("}t") or t.tag == "t")
                elif ctype == "b" and v_el is not None and v_el.text:
                    val = "TRUE" if v_el.text == "1" else "FALSE"
                elif v_el is not None and v_el.text is not None:
                    val = v_el.text
                vals[col] = str(val).strip()
            if not vals:
                continue
            width = max(vals.keys()) + 1 if vals else 0
            rows.append([vals.get(i, "") for i in range(width)])
        out.append({"sheet": sname, "rows": rows})
    return out


def load_tables(path: Any) -> List[Dict[str, Any]]:
    """Load all sheets/tables from a CSV/TSV or XLSX file."""
    p = Path(str(path))
    if not p.is_file():
        raise FileNotFoundError(str(p))
    ext = p.suffix.lower()
    if ext in (".csv", ".tsv", ".txt"):
        return load_csv(p)
    if ext in (".xlsx", ".xlsm"):
        return _xlsx_tables(p.read_bytes(), p.name)
    raise ValueError(f"unsupported table type: {ext or '(none)'} (supported: .csv .tsv .xlsx)")


# ----------------------------------------------------------------------------
# PDF tables
# ----------------------------------------------------------------------------
def _render_rows(rows: Sequence[Sequence[Any]], max_rows: int = 200, max_cols: int = 30) -> List[str]:
    out: List[str] = []
    for r in list(rows)[:max_rows]:
        cells = [re.sub(r"\s+", " ", str(c if c is not None else "")).strip().replace("|", "/") for c in list(r)[:max_cols]]
        if any(cells):
            out.append(" | ".join(cells))
    return out


def _pdfplumber_tables(raw: bytes, max_pages: int) -> Tuple[List[str], int]:
    import pdfplumber  # type: ignore

    lines: List[str] = []
    table_count = 0
    with pdfplumber.open(io.BytesIO(raw)) as pdf:
        for pi, page in enumerate(pdf.pages[:max_pages], 1):
            try:
                tables = page.extract_tables() or []
            except Exception:
                tables = []
            for ti, table in enumerate(tables, 1):
                rendered = _render_rows(table)
                if not rendered:
                    continue
                table_count += 1
                lines.append(f"[TABLE p{pi}.{ti} rows={len(table)} cols={max((len(r) for r in table), default=0)}]")
                lines.extend(rendered)
                lines.append(f"[/TABLE p{pi}.{ti}]")
    return lines, table_count


def _pypdf_position_items(raw: bytes, max_pages: int) -> List[Tuple[int, List[Tuple[float, float, str]]]]:
    from pypdf import PdfReader  # type: ignore

    reader = PdfReader(io.BytesIO(raw))
    pages: List[Tuple[int, List[Tuple[float, float, str]]]] = []
    for pi, page in enumerate(reader.pages[:max_pages], 1):
        items: List[Tuple[float, float, str]] = []

        def visitor(text: Any, cm: Any, tm: Any, _font: Any, _size: Any) -> None:
            s = str(text or "").strip()
            if not s:
                return
            try:
                x = float(tm[4])
                y = float(tm[5])
            except Exception:
                return
            items.append((x, y, s))

        try:
            page.extract_text(visitor_text=visitor)
        except Exception:
            try:
                txt = page.extract_text() or ""
                for ln in txt.splitlines():
                    if ln.strip():
                        items.append((0.0, float(len(items)), ln.strip()))
            except Exception:
                pass
        pages.append((pi, items))
    return pages


def _cluster_lines_and_columns(items: Sequence[Tuple[float, float, str]]) -> List[List[str]]:
    """Turn absolutely-positioned PDF text chunks into rows/columns."""
    if not items:
        return []
    # Group items into visual lines by y (PDF origin is bottom-left, higher y = higher on page).
    ordered = sorted(items, key=lambda t: (-round(t[1], 1), t[0]))
    line_groups: List[List[Tuple[float, float, str]]] = []
    for item in ordered:
        if not line_groups:
            line_groups.append([item])
            continue
        prev_y = line_groups[-1][0][1]
        tol = max(2.0, min(6.0, abs(prev_y) * 0.004 + 2.0))
        if abs(item[1] - prev_y) <= tol:
            line_groups[-1].append(item)
        else:
            line_groups.append([item])
    # Estimate column anchors from x positions of line starts plus large x gaps.
    x_positions = sorted({round(it[0] / 6.0) * 6.0 for grp in line_groups for it in grp})
    anchors: List[float] = []
    for x in x_positions:
        if not anchors or x - anchors[-1] > 18.0:
            anchors.append(x)
    if len(anchors) < 2:
        # No multi-column structure: join each line into one cell.
        rows: List[List[str]] = []
        for grp in line_groups:
            txt = " ".join(s for _, _, s in sorted(grp, key=lambda t: t[0])).strip()
            if txt:
                rows.append([txt])
        return rows
    rows = []
    for grp in line_groups:
        cells: Dict[int, List[str]] = {i: [] for i in range(len(anchors))}
        for x, _y, s in sorted(grp, key=lambda t: t[0]):
            col = 0
            for i, ax in enumerate(anchors):
                if x + 8.0 >= ax:
                    col = i
            cells[col].append(s)
        row = [" ".join(parts).strip() for parts in (cells[i] for i in range(len(anchors)))]
        if any(row):
            rows.append(row)
    return rows


def pdf_tables(path: Any, max_pages: int = 20, max_rows: int = 200) -> str:
    """Extract PDF tables (pdfplumber -> pypdf coordinates -> plain-text hint)."""
    p = Path(str(path))
    if not p.is_file():
        return f"ERROR: pdf not found: {path}"
    raw = p.read_bytes()
    lines: List[str] = [f"PDF_TABLES file={p.name} bytes={len(raw)}"]
    try:
        table_lines, count = _pdfplumber_tables(raw, max_pages)
        if count:
            lines.append(f"mode=pdfplumber tables={count}")
            lines.extend(table_lines[: max_rows * 3])
            return "\n".join(lines)
        lines.append("mode=pdfplumber tables=0 (no ruled tables detected)")
    except ImportError:
        lines.append("hint=pdfplumber_not_installed; falling back to pypdf coordinate clustering")
    except Exception as exc:
        lines.append(f"hint=pdfplumber_failed({type(exc).__name__}: {str(exc)[:120]}); falling back to pypdf")
    try:
        pages = _pypdf_position_items(raw, max_pages)
    except ImportError:
        lines.append("mode=plain-text-fallback; ERROR: neither pdfplumber nor pypdf installed; install pypdf/pdfplumber for table extraction")
        return "\n".join(lines)
    except Exception as exc:
        lines.append(f"ERROR: pypdf extraction failed: {type(exc).__name__}: {str(exc)[:160]}")
        return "\n".join(lines)
    mode = "pypdf-coords"
    table_count = 0
    out_lines: List[str] = list(lines)
    for pi, items in pages:
        rows = _cluster_lines_and_columns(items)
        if not rows:
            continue
        if len(rows) >= 2 and any(len(r) > 1 for r in rows):
            cols = max(len(r) for r in rows)
            table_count += 1
            out_lines.append(f"[TABLE p{pi}.1 rows={len(rows)} cols={cols}]")
            out_lines.extend(_render_rows(rows, max_rows=max_rows))
            out_lines.append(f"[/TABLE p{pi}.1]")
        else:
            out_lines.append(f"--- page {pi} text ---")
            out_lines.extend(" ".join(r) for r in rows[:max_rows])
    if table_count:
        out_lines.insert(1, f"mode={mode} tables={table_count} (pdfplumber not installed; table grid inferred from text coordinates)")
    else:
        out_lines.append("mode=plain-text-fallback tables=0 (no columnar layout detected; pypdf/pdfplumber optional)")
    return "\n".join(out_lines)[:40000]


# ----------------------------------------------------------------------------
# Cross-file summary
# ----------------------------------------------------------------------------
def _to_number(value: Any) -> Optional[float]:
    s = str(value or "").strip().replace(",", "").replace("，", "")
    if not s or s in ("-", "—", "N/A", "n/a"):
        return None
    pct = s.endswith("%")
    if pct:
        s = s[:-1]
    m = re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", s)
    if not m:
        return None
    try:
        v = float(s)
        return v / 100.0 if pct else v
    except Exception:
        return None


def _table_columns(rows: Sequence[Sequence[str]]) -> Tuple[List[str], List[List[str]]]:
    rows = [list(r) for r in rows if any(str(c).strip() for c in r)]
    if not rows:
        return [], []
    header = [str(c).strip() for c in rows[0]]
    # Pad header if first row is narrower than data rows.
    width = max(len(header), max(len(r) for r in rows[1:] or [[]]))
    header = header + [f"col{i + 1}" for i in range(len(header), width)]
    header = [h or f"col{i + 1}" for i, h in enumerate(header)]
    body = [list(r) + [""] * (width - len(r)) for r in rows[1:]]
    return header, body


def cross_summarize(paths: Sequence[Any], key: str = "", max_numeric_cols: int = 12) -> str:
    """Summarize multiple CSV/XLSX files and overlap on a key column."""
    files = [str(p) for p in paths]
    lines: List[str] = [f"CROSS_SUMMARY files={len(files)}"]
    key_counts: Dict[str, Dict[str, int]] = {}
    all_keys: Dict[str, int] = {}
    for path in files:
        try:
            tables = load_tables(path)
        except Exception as exc:
            lines.append(f"ERROR loading {path}: {type(exc).__name__}: {str(exc)[:160]}")
            continue
        for table in tables:
            sheet = table.get("sheet") or Path(path).name
            rows = table.get("rows") or []
            header, body = _table_columns(rows)
            if not header:
                lines.append(f"[{Path(path).name} :: {sheet}] empty")
                continue
            lines.append(f"[{Path(path).name} :: {sheet}] data_rows={len(body)} columns={len(header)}")
            lines.append("  columns: " + ", ".join(header[:40]))
            numeric_found = 0
            for ci, col in enumerate(header[:max_numeric_cols * 2]):
                vals = [_to_number(r[ci]) for r in body if ci < len(r)]
                nums = [v for v in vals if v is not None]
                if len(nums) >= max(1, min(2, len(body))) and len(nums) >= len(body) * 0.5:
                    total = sum(nums)
                    avg = total / len(nums)
                    lines.append(
                        f"  numeric {col}: n={len(nums)} sum={total:.6g} mean={avg:.6g} "
                        f"min={min(nums):.6g} max={max(nums):.6g}"
                    )
                    numeric_found += 1
                    if numeric_found >= max_numeric_cols:
                        break
            if key:
                ki = -1
                for i, h in enumerate(header):
                    if h.strip().lower() == str(key).strip().lower():
                        ki = i
                        break
                if ki < 0 and str(key).isdigit() and int(key) < len(header):
                    ki = int(key)
                if ki < 0:
                    lines.append(f"  key '{key}' not found in columns")
                else:
                    counts: Dict[str, int] = {}
                    for r in body:
                        k = str(r[ki]).strip() if ki < len(r) else ""
                        if k:
                            counts[k] = counts.get(k, 0) + 1
                    tag = f"{Path(path).name} :: {sheet}"
                    key_counts[tag] = counts
                    for k in counts:
                        all_keys[k] = all_keys.get(k, 0) + 1
                    lines.append(f"  key '{key}' unique={len(counts)} total={sum(counts.values())} duplicates={sum(v - 1 for v in counts.values() if v > 1)}")
    if key and key_counts:
        tags = list(key_counts.keys())
        shared = set(key_counts[tags[0]])
        for t in tags[1:]:
            shared &= set(key_counts[t])
        lines.append(f"KEY_OVERLAP key='{key}' sources={len(tags)} shared_keys={len(shared)} union_keys={len(all_keys)}")
        if len(tags) == 2:
            a, b = tags
            only_a = len(set(key_counts[a]) - set(key_counts[b]))
            only_b = len(set(key_counts[b]) - set(key_counts[a]))
            lines.append(f"  only_in[{a}]={only_a} only_in[{b}]={only_b} both={len(shared)}")
        lines.append("  sample_shared: " + ", ".join(sorted(shared)[:10]))
    return "\n".join(lines)[:30000]


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("usage: doc_tables.py tables <file.pdf|csv|xlsx>... | cross <key> <file>...")
        raise SystemExit(2)
    cmd = sys.argv[1]
    if cmd == "cross":
        k = sys.argv[2] if len(sys.argv) > 2 else ""
        print(cross_summarize(sys.argv[3:], key=k))
    else:
        for f in sys.argv[1:]:
            if str(f).lower().endswith(".pdf"):
                print(pdf_tables(f))
            else:
                print(cross_summarize([f]))