"""Structured working memory for evidence and task constraints.

The memory is intentionally small and text-based: it keeps one compact,
evidence-bearing excerpt per successful tool result so later context trimming or
final synthesis does not lose URLs, table rows or candidate facts.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .agent_contract import (
    OutputContract,
    classify_tool_result,
    contract_instruction,
    extract_task_constraints,
    normalize_cjk_variants,
    split_requested_fields,
)

from .config import settings


def estimate_tokens(text: str) -> float:
    """Lightweight tokenizer-independent budget estimate."""
    s = str(text or "")
    cjk = sum(1 for c in s if "\u4e00" <= c <= "\u9fff")
    other = max(0, len(s) - cjk)
    return cjk * 0.75 + other / 4.0


def _truncate_to_tokens(text: str, max_tokens: float) -> str:
    s = str(text or "")
    if max_tokens <= 0:
        return ""
    if estimate_tokens(s) <= max_tokens:
        return s
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if estimate_tokens(s[:mid]) <= max_tokens:
            lo = mid
        else:
            hi = mid - 1
    return s[:lo].rstrip()


def evidence_store_enabled() -> bool:
    """HB_EVIDENCE_STORE=0 restores the legacy digest / no-store behavior."""
    raw = os.environ.get("HB_EVIDENCE_STORE", "1")
    return str(raw).strip().lower() not in ("0", "false", "off", "no")


_KEY_LINE_RE = re.compile(
    r"关键|总计|合计|共计|总数|小计|结果|答案|结论|已核对|"
    r"\b(?:total|sum|count|result|answer|matches|verified|final)\b|https?://|=",
    re.I,
)


def _build_evidence_quote(text: str, fallback: str = "", max_chars: int = 1200) -> str:
    """Keep a long evidence quote useful: cap at max_chars but preserve key lines."""
    raw = str(text or "").strip() or str(fallback or "").strip()
    if len(raw) <= max_chars:
        return raw
    lines = [ln.rstrip() for ln in raw.splitlines() if ln.strip()]
    key_lines: List[str] = []
    used = 0
    for ln in lines:
        if not _KEY_LINE_RE.search(ln):
            continue
        piece = ln[:260]
        if piece in key_lines:
            continue
        if used + len(piece) + 1 > 420:
            break
        key_lines.append(piece)
        used += len(piece) + 1
    head_budget = 640
    tail_budget = 320
    sep = "\n...\n"
    key_block = sep.join(key_lines[:4])[:420]
    head = raw[:head_budget].rstrip()
    tail = raw[-tail_budget:].lstrip() if tail_budget else ""
    parts = [head]
    if key_block and key_block not in head:
        parts.append(key_block)
    if tail and tail not in head and (not key_block or tail not in key_block):
        parts.append(tail)
    out = sep.join(p for p in parts if p)
    if len(out) > max_chars:
        # Preserve the key block while trimming the head/tail fills.
        if key_block:
            room = max(0, max_chars - len(key_block) - 2 * len(sep))
            h = min(len(head), room // 2)
            t = min(len(tail), max(0, room - h))
            out = sep.join(p for p in [raw[:h].rstrip(), key_block, raw[-t:].lstrip() if t else ""] if p)
        if len(out) > max_chars:
            out = out[:max_chars].rstrip()
    return out


def _evidence_url(item: Dict[str, Any]) -> str:
    source = str(item.get("source") or "").strip()
    if re.match(r"https?://", source, re.I):
        return source
    blob = str(item.get("quote") or item.get("text") or "")
    m = re.search(r"https?://[^\s|<>\"')]+", blob)
    return m.group(0).rstrip(".,;") if m else ""


def _args_key(name: str, args: Dict[str, Any]) -> str:
    canon = json.dumps(args or {}, ensure_ascii=False, sort_keys=True, default=str)
    return f"{name}:{hashlib.sha1(canon.encode('utf-8', 'replace')).hexdigest()}"


def _summarize_computation(text: str, max_chars: int = 560) -> str:
    """Keep numeric/table/comparison lines from code output, not just the head.

    Multiple image-analysis scripts often print exploratory noise first and the
    decisive table at the end.  Plain whitespace-collapse + prefix truncation
    loses exactly the computed result; this scorer keeps informative lines in
    their original order.
    """
    lines = [
        re.sub(r"[ \t]+", " ", ln).strip()
        for ln in str(text or "").splitlines()
        if ln.strip() and not ln.lstrip().startswith("[Time note:")
    ]
    if not lines:
        return ""
    comp_re = re.compile(
        r"\b(?:epoch|step|acc|accuracy|val|loss|score|higher|lower|above|below|"
        r"min|max|mean|range|count|bbox|bounds|pixel|diff|vs|median|total)\b|"
        r"较高|较低|上方|下方|高于|低于|共\s*\d+|\d+\s*条|比较",
        re.I,
    )

    def score(ln: str) -> float:
        nums = re.findall(r"-?\d+(?:\.\d+)?%?", ln)
        s = 0.0
        if len(nums) >= 2:
            s += 2.5
        if "|" in ln or "\t" in ln or comp_re.search(ln):
            s += 1.8
        if re.search(r"[=:→>]", ln):
            s += 0.8
        if len(nums) >= 2 and (">" in ln or "<" in ln):
            # Comparison/ordering table rows (e.g. chart epoch order L2>wd).
            s += 2.6
        if 6 <= len(ln) <= 200:
            s += 0.7
        if len(ln) > 360:
            s -= 1.5
        if re.fullmatch(r"-?\d+(?:\.\d+)?%?", ln.strip()):
            # A standalone number is usually the program's final count/sum.
            s += 4.0
        if re.search(r"(?i)\b(?:total|count|sum|result|answer|matches)\b|总数|合计|共计|总计|小计|符合条件|满足条件", ln):
            s += 2.2
        if re.match(r"^(?:from\s|import\s|[A-Za-z_][\w.]*\s*=|def\s|for\s|while\s|if\s|print\()", ln):
            s -= 1.5
        return s

    ranked = sorted(
        ((score(ln), idx, ln) for idx, ln in enumerate(lines)),
        key=lambda x: (-x[0], x[1]),
    )
    picked: List[tuple] = []
    used = 0
    for sc, idx, ln in ranked:
        if sc <= 0:
            continue
        piece = ln[:220]
        if used + len(piece) + 1 > max_chars:
            if picked:
                continue
            piece = piece[:max_chars]
        picked.append((idx, piece))
        used += len(piece) + 1
        if used >= max_chars - 20:
            break
    if not picked:
        picked = list(enumerate(ln[:220] for ln in lines[:8]))
    picked.sort(key=lambda x: x[0])
    # Keep the decisive result lines at the very front so later per-entry
    # truncation in the digest cannot silently drop a total/count that was
    # computed near the end of a long script output.
    key_res_phrases = re.compile(
        r"(?i)\b(?:total|count|sum|result|answer|matches)\b|总数|合计|共计|总计|小计|符合条件|满足条件"
    )
    key_comparison = re.compile(r"(?i)\b(?:higher|lower|above|below)\b|高于|低于|上方|下方|较高|较低")
    key_rows: List[str] = []
    for sc, idx, ln in ranked:
        is_standalone_num = bool(re.fullmatch(r"-?\d+(?:\.\d+)?%?", ln.strip()))
        is_key = is_standalone_num or bool(key_res_phrases.search(ln)) or bool(key_comparison.search(ln) and "|" in ln)
        if not is_key:
            continue
        piece = ln[:220]
        if piece not in key_rows:
            key_rows.append(piece)
        if len(key_rows) >= 3:
            break
    body = "\n".join(ln for _, ln in picked)
    if key_rows and len(lines) > 3:
        prefix = "KEY: " + " | ".join(key_rows[:3]) + "\n"
        if not body.startswith(prefix):
            body = (prefix + body)[:max_chars]
    return body[:max_chars]


def _query_terms(*texts: str) -> List[str]:
    terms: List[str] = []
    for text in texts:
        s = str(text or "")
        for m in re.findall(r"20\d{2}|\d{1,2}月|[A-Za-z0-9]{3,}|[\u4e00-\u9fff]{2,6}", s):
            t = m.lower()
            if t and t not in terms:
                terms.append(t)
    return terms[:80]


def _salient_web_excerpt(text: str, terms: Sequence[str], max_chars: int = 1000) -> str:
    """Pick information-bearing lines instead of a page's header/navigation.

    Web pages often start with menus, logos and CSS text; truncating from the
    top loses list rows/dates.  This scores lines by date/number/keyword signals
    and keeps the best lines in original order.
    """
    raw_lines = [re.sub(r"\s+", " ", ln).strip() for ln in str(text or "").splitlines()]
    body: List[str] = []
    skip_prefixes = (
        "URL:", "HTTP:", "Title:", "Saved:", "Content-Type:", "Image size:",
        "Image URLs", "(Fetch an image", "(Image binary", "FETCH ", "ERROR:",
        "[Decision layer]", "[Time note", "[via reader",
        "(tables on page", "(page text", "(PDF had", "(Unsupported",
        "(extract failed",
    )
    for ln in raw_lines:
        if not ln or set(ln) <= set("=-_ "):
            continue
        if any(ln.startswith(p) for p in skip_prefixes):
            continue
        body.append(ln)
    if not body:
        body = [re.sub(r"\s+", " ", str(text or ""))[:max_chars]]

    nav_re = re.compile(
        r"^(?:登录|注册|首页|导航|English|中文|关于我们|联系我们|版权所有|Copyright|隐私|使用条款|"
        r"首页\s*[:：]|当前位置\s*[:：])",
        re.I,
    )
    date_re = re.compile(r"20\d{2}[-/.年]\d{1,2}|\d{1,2}月\d{1,2}日|20\d{2}\s*年|\b\d{1,2}:\d{2}\b")

    def score(ln: str) -> float:
        low = ln.lower()
        s = 0.0
        if date_re.search(ln):
            s += 4.0
        if any(t in low for t in terms):
            s += 4.0
        if re.search(r"\d", ln):
            s += 1.0
        if 8 <= len(ln) <= settings.memory_snippet_chars:
            s += 1.0
        elif len(ln) > 260:
            s -= 2.0
        if len(ln) < 4:
            s -= 2.0
        if nav_re.search(ln) and len(ln) < 50:
            s -= 2.0
        nav_hits = len(re.findall(r"首页|学院概况|师资|人才培养|科学研究|党建|招生就业|学生工作|通知公告|版权所有|联系我们|隐私|网站地图", ln))
        if nav_hits >= 2 and len(ln) < 160:
            s -= 10.0
        return s

    ranked = sorted(
        ((score(ln), idx, ln) for idx, ln in enumerate(body)),
        key=lambda x: (-x[0], x[1]),
    )
    positive = [x for x in ranked if x[0] > 0]
    picked = sorted((positive or ranked[:8])[:16], key=lambda x: x[1])
    excerpt = " / ".join(ln for _, _, ln in picked)
    if len(excerpt) < 140:
        excerpt = " / ".join(body[:10])
    return excerpt[:max_chars]


class WorkingMemory:
    def __init__(self, prompt: str, contract: OutputContract, max_items: int = 14) -> None:
        self.prompt = str(prompt or "")
        self.contract = contract
        self.max_items = max_items
        self.evidence: List[Dict[str, Any]] = []
        self.excluded: List[str] = []
        self.notes: List[str] = []
        self.candidates: Dict[str, str] = {}
        self.fields: List[str] = split_requested_fields(self.prompt)
        self.constraints: List[str] = extract_task_constraints(self.prompt)
        self.tool_failures: List[Dict[str, str]] = []
        self._next_evidence_seq = 1
        self._evidence_shown = 0

    @staticmethod
    def _looks_failed(text: str) -> bool:
        t = str(text or "").strip()
        if not t:
            return True
        if t.startswith("ERROR:") or t.startswith("TOOL ERROR") or "Traceback (most recent call last)" in t:
            return True
        if t.startswith(("FETCH FAILED", "FETCH SKIPPED", "FETCH BLOCKED", "No results")):
            return True
        if re.match(r"^HTTP\s+[45]\d\d\b", t):
            return True
        return False

    @staticmethod
    def _supports_field(field: str, text: str) -> bool:
        low = normalize_cjk_variants(text).lower()
        f = normalize_cjk_variants(field).lower()
        for word in re.findall(r"[a-z0-9]{2,}", f):
            if word in low:
                return True
        for chunk in re.findall(r"[\u4e00-\u9fff]{2,}", f):
            if chunk in low:
                return True
            if any(chunk[i:i + 2] in low for i in range(len(chunk) - 1)):
                return True
        return False

    def _fields_for_text(self, text: str) -> List[int]:
        return [
            idx for idx, field in enumerate(self.fields, 1)
            if self._supports_field(field, text)
        ]

    def _summarize(self, name: str, args: Dict[str, Any], result: str) -> List[Dict[str, Any]]:
        text = str(result or "").strip()
        if self._looks_failed(text):
            return []
        entries: List[Dict[str, Any]] = []
        now = round(time.time(), 3)
        if name == "web_search":
            blocks = re.split(r"\n(?=Query: )", text)
            for block in blocks[:4]:
                lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
                if not lines:
                    continue
                query = lines[0].replace("Query:", "").strip()
                kept = [f"query={query}"]
                # Keep URL + snippet pairs for the first 2 results.
                hits = 0
                source_url = ""
                for i, ln in enumerate(lines[1:]):
                    if ln.startswith("URL:") and not source_url:
                        source_url = ln.replace("URL:", "").strip()
                    if ln.startswith("URL:") or ln.startswith("Snippet:"):
                        kept.append(ln[:260])
                        if ln.startswith("Snippet:"):
                            hits += 1
                            if hits >= 2:
                                break
                if hits == 0:
                    kept.append("(no snippet hits)")
                body = " | ".join(kept)[:700]
                entries.append({
                    "tool": name,
                    "kind": "search",
                    "label": f"web_search: {query[:80]}",
                    "_key": f"web_search:{query.strip().lower()}",
                    "source": source_url or f"query={query}",
                    "observed_at": now,
                    "supports_fields": self._fields_for_text(body),
                    "text": body,
                })
        elif name == "web_fetch":
            separator = "\n\n" + ("=" * 70) + "\n\n"
            parts = text.split(separator) if separator in text else [text]
            requested = args.get("urls")
            if not isinstance(requested, list):
                requested = [args.get("url") or ""]
            focus_terms = _query_terms(str(args.get("focus") or ""), self.prompt)
            for idx, part in enumerate(parts[:4]):
                p_lines = [ln.strip() for ln in part.splitlines() if ln.strip()]
                url = next(
                    (ln.split(":", 1)[1].strip() for ln in p_lines if ln.startswith("URL:")),
                    "",
                )
                if not url and idx < len(requested):
                    url = str(requested[idx] or "")
                title = next((ln for ln in p_lines if ln.lower().startswith("title:")), "")
                title = title.split(":", 1)[1].strip() if ":" in title else title
                excerpt = _salient_web_excerpt(part, focus_terms, 1000)
                # Image URLs are actionable evidence (download/OCR/chart in a
                # later round). Keep them even when the prose excerpt is full.
                img_url_line = next(
                    (ln for ln in p_lines if ln.startswith("Image URLs") and "http" in ln),
                    "",
                )
                entry_text = (
                    (f"{title} | " if title else "")
                    + excerpt
                    + (f" | {img_url_line[:420]}" if img_url_line and img_url_line not in excerpt else "")
                    + (f" | source: {url[:140]}" if url else "")
                )
                entries.append({
                    "tool": name,
                    "kind": "fetch",
                    "label": f"web_fetch: {url[:110] or 'page'}",
                    "_key": f"{_args_key(name, args)}#{idx}",
                    "source": url,
                    "observed_at": now,
                    "supports_fields": self._fields_for_text(entry_text),
                    "text": entry_text,
                })
        else:
            args_txt = json.dumps(args, ensure_ascii=False)[:settings.memory_snippet_chars]
            if name == "run_python":
                body = _summarize_computation(text, max_chars=560)
            else:
                body = re.sub(r"\s+", " ", text)[:480]
            entry_text = f"{args_txt} =>\n{body}" if body else args_txt
            source = str(
                args.get("path") or args.get("url") or args.get("command") or args.get("query") or name
            )[:settings.memory_snippet_chars]
            kind = "file" if name in ("read_file", "write_file", "list_files") else (
                "computation" if name in ("run_python", "run_command") else "other"
            )
            entries.append({
                "tool": name,
                "kind": kind,
                "label": f"{name}: {args_txt[:80]}",
                "_key": _args_key(name, args),
                "source": source,
                "observed_at": now,
                "supports_fields": self._fields_for_text(entry_text),
                "text": entry_text,
            })
        return entries

    def add_tool_result(self, name: str, args: Dict[str, Any], result: Any) -> int:
        if isinstance(result, str):
            text = result.strip()
            failed = self._looks_failed(text)
            status = str(classify_tool_result(text).get("status") or "failed") if failed else "ok"
        else:
            text = str(getattr(result, "content", result) or "").strip()
            ok_attr = getattr(result, "ok", None)
            status = str(getattr(result, "status", "") or "")
            failed = (ok_attr is False) or self._looks_failed(text)
            if failed and not status:
                status = str(classify_tool_result(text).get("status") or "failed")
        if failed:
            self.tool_failures.append({
                "tool": str(name),
                "status": status or "failed",
                "at": str(round(time.time(), 3)),
            })
            if len(self.tool_failures) > 20:
                self.tool_failures = self.tool_failures[-20:]
            return 0
        added_count = 0
        fallback_key = _args_key(name, args)
        store_enabled = evidence_store_enabled()
        quote_tools = ("read_file", "write_file", "run_python", "run_command")
        for item in self._summarize(name, args, text):
            key = str(item.get("_key") or fallback_key)
            item["_key"] = key
            if store_enabled:
                quote_src = text if name in quote_tools else str(item.get("text") or text)
                item["quote"] = _build_evidence_quote(quote_src, str(item.get("text") or ""))
                item["status"] = "ok"
            # Only an exact duplicate call (same full args / same query / same
            # fetch part) replaces an old entry.  Similar scripts whose first
            # 80 chars match must keep separate evidence entries.
            replaced = False
            for idx, old in enumerate(self.evidence):
                if old.get("_key") == key:
                    if store_enabled:
                        old_id = old.get("id")
                        if old_id:
                            item["id"] = old_id
                        else:
                            item["id"] = f"E{self._next_evidence_seq}"
                            self._next_evidence_seq += 1
                    self.evidence[idx] = item
                    replaced = True
                    break
            if not replaced:
                if store_enabled:
                    item["id"] = f"E{self._next_evidence_seq}"
                    self._next_evidence_seq += 1
                self.evidence.append(item)
                added_count += 1
        if len(self.evidence) > self.max_items:
            self.evidence = self.evidence[-self.max_items:]
        if not store_enabled:
            for idx, item in enumerate(self.evidence, 1):
                item["id"] = f"E{idx}"
        return added_count

    def add_excluded(self, item: str) -> None:
        item = str(item or "").strip()
        if item and item not in self.excluded:
            self.excluded.append(item[:140])

    def add_candidate(self, name: str, status: str = "candidate", reason: str = "") -> None:
        name = str(name or "").strip()
        if not name:
            return
        self.candidates[name[:100]] = (f"{status}: {reason}" if reason else status)[:160]

    def evidence_text(self) -> str:
        return "\n".join(str(item.get("text") or "") for item in self.evidence)

    def evidence_report(self) -> List[Dict[str, Any]]:
        """Structured field-level evidence view (source/time/field support)."""
        return [
            {
                "id": item.get("id") or f"E{idx + 1}",
                "tool": item.get("tool"),
                "kind": item.get("kind"),
                "source": item.get("source"),
                "url": _evidence_url(item),
                "observed_at": item.get("observed_at"),
                "supports_fields": item.get("supports_fields") or [],
                "chars": len(str(item.get("quote") or item.get("text") or "")),
            }
            for idx, item in enumerate(self.evidence)
        ]

    def evidence_store_enabled(self) -> bool:
        return evidence_store_enabled()

    def evidence_shown(self) -> int:
        return int(self._evidence_shown)

    def evidence_store_entries(self) -> List[Dict[str, Any]]:
        entries: List[Dict[str, Any]] = []
        for idx, item in enumerate(self.evidence):
            quote = str(item.get("quote") or item.get("text") or "")
            entries.append({
                "id": str(item.get("id") or f"E{idx + 1}"),
                "kind": str(item.get("kind") or "other"),
                "source": str(item.get("source") or ""),
                "url": _evidence_url(item),
                "quote": quote,
                "supports_fields": list(item.get("supports_fields") or []),
                "observed_at": item.get("observed_at"),
                "status": str(item.get("status") or "ok"),
                "tool": item.get("tool"),
                "chars": len(quote),
            })
        return entries

    def evidence_store_payload(self) -> Dict[str, Any]:
        entries = self.evidence_store_entries()
        return {
            "version": 1,
            "enabled": evidence_store_enabled(),
            "total": len(entries),
            "shown": self.evidence_shown(),
            "entries": entries,
        }

    def save_evidence_store(self, path: Any) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.evidence_store_payload(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def read_evidence(self, evidence_id: str) -> Optional[str]:
        wanted = str(evidence_id or "").strip().upper()
        if wanted and not wanted.startswith("E"):
            wanted = "E" + wanted
        for item in self.evidence:
            if str(item.get("id") or "").upper() == wanted:
                return str(item.get("quote") or item.get("text") or "")
        return None

    def field_evidence_coverage(self) -> Dict[str, List[str]]:
        coverage: Dict[str, List[str]] = {}
        for idx, field in enumerate(self.fields, 1):
            ids = []
            for item_idx, item in enumerate(self.evidence, 1):
                fields = item.get("supports_fields")
                if fields is None:
                    fields = self._fields_for_text(str(item.get("text") or ""))
                if idx in fields:
                    ids.append(item.get("id") or f"E{item_idx}")
            coverage[f"F{idx}"] = ids
        return coverage

    def relevant_evidence_count(self, answer: str) -> int:
        from .agent_contract import answer_evidence_overlap

        a = str(answer or "").strip()
        if not a:
            return 0
        count = 0
        for item in self.evidence:
            if answer_evidence_overlap(a, str(item.get("text") or "")) > 0.0:
                count += 1
            else:
                # Numerical answers may be transformed/wrapped; count any
                # number token present in evidence as relevant support.
                nums = re.findall(r"\d+(?:\.\d+)?", a)
                body = str(item.get("text") or "")
                if nums and any(n in body for n in nums):
                    count += 1
        return count

    def failure_statuses(self) -> List[str]:
        return list(dict.fromkeys(str(x.get("status")) for x in self.tool_failures[-8:]))

    def add_note(self, note: str) -> None:
        note = str(note or "").strip()
        if note and note not in self.notes:
            self.notes.append(note[:200])

    def has_evidence(self) -> bool:
        return bool(self.evidence)

    def evidence_count(self) -> int:
        return len(self.evidence)

    def pending_image_urls(self, limit: int = 3) -> List[str]:
        """Image URLs seen in fetched pages but not downloaded/inspected yet."""
        urls: List[str] = []
        for item in self.evidence:
            text = str(item.get("text") or "")
            for m in re.finditer(
                r"https?://[^\s|<>\"')]+\.(?:jpe?g|png|webp|gif|bmp)(?:\?[^\s|<>\"')]*)?",
                text, re.I,
            ):
                url = m.group(0).rstrip(".,;")
                if url not in urls:
                    urls.append(url)
        if not urls:
            return []
        all_text = "\n".join(str(item.get("text") or "") for item in self.evidence)
        saved_paths = re.findall(r"Saved:\s*([^\s|]+)", all_text)
        computed_text = "\n".join(
            str(item.get("text") or "")
            for item in self.evidence
            if item.get("tool") in ("run_python", "run_command")
        )
        pending: List[str] = []
        for url in urls:
            base = re.split(r"[?#]", url)[0].rstrip("/").split("/")[-1]
            stem = re.sub(r"\.[A-Za-z0-9]+$", "", base)
            token = re.sub(r"[^A-Za-z0-9_-]", "", stem)[:18]
            if token and any(token in sp for sp in saved_paths):
                continue
            if token and token in computed_text:
                continue
            pending.append(url)
            if len(pending) >= limit:
                break
        return pending

    def digest(self, max_chars: int = 3400, max_tokens: Optional[float] = None) -> str:
        if not evidence_store_enabled():
            return self._digest_legacy(max_chars=max_chars, max_tokens=max_tokens)
        return self._digest_store(max_chars=max_chars, max_tokens=max_tokens)

    def _digest_head_tail(self) -> tuple:
        head_parts = [contract_instruction(self.contract), "", "[SCRATCHPAD / WORKING MEMORY]"]
        if self.fields:
            head_parts.append("Checklist (answer every requested clause in order): " + " | ".join(
                f"F{i}={f[:120]}" for i, f in enumerate(self.fields, 1)
            ))
        if self.constraints:
            head_parts.append("Constraints: " + "; ".join(self.constraints))
        coverage = self.field_evidence_coverage()
        if coverage:
            head_parts.append("Field evidence map: " + "; ".join(
                f"{field}->{','.join(ids) if ids else '?'}" for field, ids in coverage.items()
            ))
        if self.candidates:
            head_parts.append("Candidates: " + "; ".join(
                f"{k} [{v}]" for k, v in list(self.candidates.items())[:8]
            ))
        head = "\n".join(head_parts)
        tail_parts: List[str] = []
        if self.excluded:
            tail_parts.append("Excluded/rejected: " + "; ".join(self.excluded))
        if self.notes:
            tail_parts.append("Notes: " + "; ".join(self.notes))
        if self.tool_failures:
            tail_parts.append("Tool failures: " + "; ".join(
                f"{x.get('tool')}={x.get('status')}" for x in self.tool_failures[-4:]
            ))
        status = (
            "Evidence collected; verify every checklist clause and contract field before finalizing."
            if self.evidence
            else "No evidence yet; use the appropriate tool before answering (or state uncertainty only if no tool path exists)."
        )
        tail_parts.append("Status: " + status)
        return head, "\n".join(tail_parts)

    @staticmethod
    def _digest_fits(text: str, max_chars: int, max_tokens: Optional[float]) -> bool:
        if len(text) > max_chars:
            return False
        if max_tokens is not None and estimate_tokens(text) > float(max_tokens):
            return False
        return True

    def _digest_store(self, max_chars: int, max_tokens: Optional[float]) -> str:
        head, tail = self._digest_head_tail()
        evidence = self.evidence[-14:]
        if not evidence:
            out = head + "\nNo successful tool evidence has been collected yet.\n" + tail
            self._evidence_shown = 0
            return out

        def index_lines(compact: bool) -> List[str]:
            lines = ["Evidence index:"]
            for item in evidence:
                eid = str(item.get("id") or "E?")
                tool = str(item.get("tool") or "?")
                source = str(item.get("source") or item.get("url") or tool)
                fields = item.get("supports_fields") or []
                fpart = f" [F{','.join(str(x) for x in fields)}]" if fields else ""
                if compact:
                    lines.append(f"{eid} [{tool}] {source[:90]}{fpart}"[:180])
                else:
                    snippet = re.sub(r"\s+", " ", str(item.get("text") or item.get("quote") or ""))[:64]
                    lines.append(
                        f"{eid} [{tool}] {source[:100]}{fpart} :: {snippet}"[:190]
                    )
            return lines

        def latest_entries() -> List[Dict[str, Any]]:
            return evidence[-2:]

        def latest_body(item: Dict[str, Any]) -> str:
            if item.get("tool") in ("run_python", "run_command"):
                return str(item.get("text") or item.get("quote") or "")
            return str(item.get("quote") or item.get("text") or "")

        def build_text(idx_lines: List[str], cap: int) -> tuple:
            latest_lines = ["Latest complete:"]
            for item in latest_entries():
                eid = str(item.get("id") or "E?")
                tool = str(item.get("tool") or "?")
                prefix = f"{eid} [{tool}]: "
                body = latest_body(item)
                room = max(24, cap - len(prefix))
                body = _build_evidence_quote(body, "", max_chars=room)
                latest_lines.append(prefix + body)
            text = head + "\n" + "\n".join(idx_lines) + "\n" + "\n".join(latest_lines) + "\n" + tail
            return text, len(latest_entries())

        for compact in (False, True):
            idx_lines = index_lines(compact)
            for cap in (1200, 900, 700, 520, 380, 260, 160, 90, 50):
                out, shown = build_text(idx_lines, cap)
                if self._digest_fits(out, max_chars, max_tokens):
                    self._evidence_shown = max(1, shown)
                    return out

        # Very tight budgets: keep the tail (Status / failures) intact and fit
        # a compact evidence block into whatever remains.
        idx_lines = index_lines(True)
        minimal_block = "\n".join(idx_lines + ["Latest complete:"] + [
            f"{item.get('id') or 'E?'} [{item.get('tool') or '?'}]: "
            + re.sub(r"\s+", " ", latest_body(item))[:60]
            for item in latest_entries()
        ])
        prefix = head + "\n" + minimal_block
        avail_chars = max(40, max_chars - len(tail) - 1)
        if len(prefix) > avail_chars:
            prefix = prefix[: max(0, avail_chars - 12)].rstrip() + "\n...[truncated]"
        if max_tokens is not None:
            tail_tokens = estimate_tokens(tail)
            rem = max(12.0, float(max_tokens) - tail_tokens - 1.0)
            if estimate_tokens(prefix) > rem:
                prefix = _truncate_to_tokens(prefix, rem)
        out = (prefix + "\n" + tail) if prefix else tail
        if len(out) > max_chars:
            out = out[-max_chars:]
        if max_tokens is not None and estimate_tokens(out) > float(max_tokens):
            tail_tokens = estimate_tokens(tail)
            rem = max(8.0, float(max_tokens) - tail_tokens - 1.0)
            prefix = _truncate_to_tokens(prefix, rem)
            out = (prefix + "\n" + tail) if prefix else tail
        self._evidence_shown = max(1, len(latest_entries())) if "Latest complete" in out else 0
        return out

    def _digest_legacy(self, max_chars: int = 3400, max_tokens: Optional[float] = None) -> str:
        head_parts = [contract_instruction(self.contract), "", "[SCRATCHPAD / WORKING MEMORY]"]
        if self.fields:
            head_parts.append("Checklist (answer every requested clause in order): " + " | ".join(
                f"F{i}={f[:120]}" for i, f in enumerate(self.fields, 1)
            ))
        if self.constraints:
            head_parts.append("Constraints: " + "; ".join(self.constraints))
        coverage = self.field_evidence_coverage()
        if coverage:
            head_parts.append("Field evidence map: " + "; ".join(
                f"{field}->{','.join(ids) if ids else '?'}" for field, ids in coverage.items()
            ))
        if self.candidates:
            head_parts.append("Candidates: " + "; ".join(
                f"{k} [{v}]" for k, v in list(self.candidates.items())[:8]
            ))
        head = "\n".join(head_parts)
        tail_parts: List[str] = []
        if self.excluded:
            tail_parts.append("Excluded/rejected: " + "; ".join(self.excluded))
        if self.notes:
            tail_parts.append("Notes: " + "; ".join(self.notes))
        if self.tool_failures:
            tail_parts.append("Tool failures: " + "; ".join(
                f"{x.get('tool')}={x.get('status')}" for x in self.tool_failures[-4:]
            ))
        status = (
            "Evidence collected; verify every checklist clause and contract field before finalizing."
            if self.evidence
            else "No evidence yet; use the appropriate tool before answering (or state uncertainty only if no tool path exists)."
        )
        tail_parts.append("Status: " + status)
        tail = "\n".join(tail_parts)

        # Keep the contract/checklist and final status intact; allocate the
        # remaining budget with extra weight for the newest evidence lines.
        # Equal per-line budgets used to clip a long run_python result in the
        # middle, dropping its final count/total; recency weighting prevents
        # decisive recent computations from being truncated away.
        evidence = self.evidence[-14:]
        if not evidence:
            evidence_lines = ["No successful tool evidence has been collected yet."]
            out = head + "\n" + "\n".join(evidence_lines) + "\n" + tail
        else:
            budget_chars = max(100, max_chars - len(head) - len(tail) - 4)
            n = len(evidence)
            weights: List[float] = []
            for i in range(n):
                recency = n - 1 - i
                if recency == 0:
                    weights.append(3.2)
                elif recency == 1:
                    weights.append(2.4)
                elif recency == 2:
                    weights.append(1.7)
                else:
                    weights.append(1.0)
            total_weight = sum(weights) or 1.0
            token_budget_total: Optional[float] = None
            if max_tokens is not None:
                used_tokens = estimate_tokens(head) + estimate_tokens(tail)
                token_budget_total = max(48.0, float(max_tokens) - used_tokens)

            def build_lines(scale: float = 1.0) -> List[str]:
                lines = []
                for i, item in enumerate(evidence, 1):
                    fields = item.get("supports_fields") or []
                    prefix = f"E{i} [{item.get('tool')}]"
                    if fields:
                        prefix += f"[F{','.join(str(x) for x in fields)}]"
                    prefix += " "
                    share = weights[i - 1] / total_weight
                    char_allow = max(24, int((budget_chars - 4 * n) * share * scale))
                    body = str(item.get("text", ""))
                    body = body[: max(1, char_allow - len(prefix))]
                    if token_budget_total is not None:
                        tok_allow = max(8.0, token_budget_total * share * scale - estimate_tokens(prefix))
                        body = _truncate_to_tokens(body, tok_allow)
                    lines.append(prefix + body)
                return lines

            scale = 1.0
            evidence_lines = build_lines(scale)
            out = head + "\n" + "\n".join(evidence_lines) + "\n" + tail
            for _ in range(6):
                too_chars = len(out) > max_chars
                too_tokens = max_tokens is not None and estimate_tokens(out) > float(max_tokens)
                if not (too_chars or too_tokens):
                    break
                scale *= 0.82
                evidence_lines = build_lines(scale)
                out = head + "\n" + "\n".join(evidence_lines) + "\n" + tail
        if len(out) > max_chars:
            # Last resort for extremely small caller budgets: keep head/status
            # and fit evidence in whatever space remains.
            avail = max_chars - len(head) - len(tail) - 4
            keep = max(8, (avail - len(evidence_lines)) // max(1, len(evidence_lines)) - 24)
            evidence_lines = [
                f"E{i} [{item.get('tool')}] {str(item.get('text', ''))[:keep]}"
                for i, item in enumerate(evidence, 1)
            ] if evidence else evidence_lines
            out = head + "\n" + "\n".join(evidence_lines) + "\n" + tail
            if len(out) > max_chars:
                out = out[: max_chars - 40].rstrip() + "\n...[working memory truncated]"
        if max_tokens is not None and estimate_tokens(out) > float(max_tokens):
            # Preserve the final status line and trim the body to the token cap.
            tail_tokens = estimate_tokens(tail)
            remaining = max(16.0, float(max_tokens) - tail_tokens)
            body = head + "\n" + "\n".join(evidence_lines)
            body = _truncate_to_tokens(body, remaining)
            out = (body + "\n" + tail) if body else tail
        return out