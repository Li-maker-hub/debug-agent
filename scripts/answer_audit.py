"""Heuristic GT audit for benchmark answer sets.

The auditor is deliberately conservative and dataset-agnostic:
* numeric answers are re-checked against explicit arithmetic in the draft
  derivation, and against CSV tables when the task exposes a simple
  roster->meters/manager->building prompt;
* multi-stage hard2 derivations are replayed (audit formula arithmetically,
  F2 checksum, L2 layer transform, S2 seal);
* textual derivations are checked for direct self-contradiction (e.g. saying
  "reverse each word" then returning the un-reversed phrase);
* anything that cannot be checked automatically is marked ``unverifiable``.

It never edits frozen datasets.  Results go to
``evals/diagnostics/answer_audit_<set>_<timestamp>.{md,json}``.
"""
from __future__ import annotations

import argparse
import ast
import base64
import csv
import io
import json
import re
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT_DIR = REPO_ROOT / "evals" / "diagnostics"

_SECTION_RE = re.compile(r"^##\s+([A-Za-z0-9_\-]+)\b[^\n]*\n(.*?)(?=\n##\s+|\Z)", re.M | re.S)
_ANSWER_RE = re.compile(r"-\s*Answer:\s*`([^`]*)`\s*\(grader=([^,)]*)(?:,\s*tolerance=([^)]*))?\)")
_DERIV_RE = re.compile(r"-\s*Derivation\s*/\s*source:\s*(.*)", re.S)
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def _norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).upper()
    s = re.sub(r"[\s,，。.;；:：'\"`]+", " ", s).strip()
    return s


def _safe_arith(expr: str) -> Optional[float]:
    """Evaluate a small arithmetic expression without eval()."""
    expr = (
        str(expr)
        .replace("×", "*")
        .replace("÷", "/")
        .replace("−", "-")
        .replace(",", "")
        .strip()
    )
    if not expr or len(expr) > 200:
        return None
    if not re.fullmatch(r"[0-9.+\-*/() ]+", expr):
        return None
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return None

    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            v = ev(node.operand)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.BinOp) and isinstance(
            node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)
        ):
            a, b = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Add):
                return a + b
            if isinstance(node.op, ast.Sub):
                return a - b
            if isinstance(node.op, ast.Mult):
                return a * b
            return a / b
        raise ValueError("unsupported")

    try:
        return float(ev(tree))
    except Exception:
        return None


def parse_draft(path: Path) -> Dict[str, Dict[str, Any]]:
    text = Path(path).read_text(encoding="utf-8")
    out: Dict[str, Dict[str, Any]] = {}
    for m in _SECTION_RE.finditer(text):
        tid, body = m.group(1), m.group(2)
        am = _ANSWER_RE.search(body)
        dm = _DERIV_RE.search(body)
        if not am:
            out[tid] = {"answer": None, "grader": "", "tolerance": None, "derivation": ""}
            continue
        tol = am.group(3)
        out[tid] = {
            "answer": am.group(1),
            "grader": (am.group(2) or "").strip(),
            "tolerance": float(tol) if tol not in (None, "", "None") else None,
            "derivation": (dm.group(1).strip() if dm else ""),
        }
    return out


def parse_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with Path(path).open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _s2_seal(text: str, key: str) -> str:
    b64 = base64.b64encode(text.encode("utf-8")).decode("ascii").rstrip("=").upper()
    key_u = key.upper()
    j = 0
    v = []
    for ch in b64:
        if "A" <= ch <= "Z":
            x = (ord(ch) - 65 + ord(key_u[j % len(key_u)]) - 65) % 26
            j += 1
            v.append(chr(x + 65))
        else:
            v.append(ch)
    atbash = "".join(
        chr(90 - (ord(c) - 65)) if "A" <= c <= "Z" else c for c in "".join(v)
    )
    return f"S2:{atbash[::-1]}:{len(text)}"


def _vigenere(text: str, key: str) -> str:
    k = key.upper()
    j = 0
    out = []
    for c in text.upper():
        if "A" <= c <= "Z":
            out.append(chr((ord(c) - 65 + ord(k[j % len(k)]) - 65) % 26 + 65))
            j += 1
        else:
            out.append(c)
    return "".join(out)


def _atbash(text: str) -> str:
    return "".join(
        chr(90 - (ord(c) - 65)) if "A" <= c <= "Z" else c for c in text.upper()
    )


def _f2_checksum(v1: str) -> str:
    if re.search(r"\d", v1):
        return str(sum(int(d) for d in re.findall(r"\d", v1)) % 10)
    if re.search(r"[A-Za-z]", v1):
        return str(sum(ord(c.upper()) - 64 for c in re.findall(r"[A-Za-z]", v1)) % 10)
    return str(sum(ord(c) for c in v1 if not c.isspace()) % 10)


def _reverse_words(text: str) -> str:
    return " ".join(w[::-1] for w in text.split())


def _rounds_to(value: float, stated: float, tol: float = 0.011) -> bool:
    return abs(round(value, 2) - stated) <= tol or abs(value - stated) <= max(tol, 1e-9)


def _check_roster_meters(task: Dict[str, Any], answer: str) -> Optional[Tuple[str, str]]:
    """Generic check for tasks with roster.csv + meters.csv + manager name."""
    files = task.get("files") or {}
    if "data/roster.csv" not in files or "data/meters.csv" not in files:
        return None
    if not re.search(r"负责人", str(task.get("prompt") or "")):
        return None
    m = re.search(r"负责人[为是：:\s“\"']*([\u4e00-\u9fff]{2,4})", str(task.get("prompt") or ""))
    if not m:
        return None
    manager = m.group(1)
    try:
        roster = list(csv.DictReader(io.StringIO(files["data/roster.csv"])))
        target = next(r["building"] for r in roster if r.get("manager") == manager)
        meters = list(csv.DictReader(io.StringIO(files["data/meters.csv"])))
    except Exception:
        return None
    sums = {2022: 0.0, 2023: 0.0}
    for row in meters:
        try:
            if row.get("building") != target:
                continue
            if (row.get("flag") or "").strip().lower() == "estimated":
                continue
            y = int(float(row.get("year") or 0))
            if y in sums:
                sums[y] += float(row.get("kwh") or 0)
        except Exception:
            continue
    try:
        ans_val = float(re.findall(r"-?\d+(?:\.\d+)?", answer)[0])
    except Exception:
        return None
    if not sums[2022]:
        return None
    actual = round((sums[2023] - sums[2022]) / sums[2022] * 100.0, 2)
    if abs(actual - ans_val) > 0.051:
        return (
            "suspect",
            f"table recompute mismatch: manager={manager} building={target} "
            f"2022={sums[2022]:g} 2023={sums[2023]:g} yoy={actual:.2f} vs answer={ans_val:g}",
        )
    return ("ok", f"roster/meters recompute consistent: {actual:.2f}")


def _check_arithmetic(derivation: str, tol: float) -> Optional[str]:
    """Return mismatch reason if an explicit arithmetic equality is false."""
    # equation fragments like 0.03*0.94/(...) = 0.2665 or 19019.08×0.89+(14.00)=16940.98
    for m in re.finditer(
        r"([0-9][0-9.\s()+\-*/×÷]*?)\s*=\s*(-?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)\s*(%?)",
        derivation,
    ):
        lhs, rhs_s, pct = m.groups()
        if not re.search(r"[+\-*/×÷]", lhs):
            continue
        lhs = lhs.strip(" ，；;:：")
        if lhs.endswith("=") or len(lhs) < 3:
            continue
        val = _safe_arith(lhs)
        if val is None:
            continue
        if "/" in rhs_s:
            rhs_val = _safe_arith(rhs_s)
            if rhs_val is None:
                continue
            ok = abs(val - rhs_val) <= 1e-6 * max(1.0, abs(val))
            if not ok:
                return f"arithmetic mismatch: {lhs}={val:g} but draft states {rhs_s}"
            continue
        rhs = float(rhs_s)
        ok = _rounds_to(val, rhs, max(tol, 0.011))
        if pct and not _rounds_to(val * 100.0, rhs, max(tol, 0.011)):
            ok = False
        if not ok and not _rounds_to(val / 100.0, rhs, max(tol, 0.011)):
            return f"arithmetic mismatch: {lhs}={val:g} but draft states {rhs:g}{pct}"
    return None


def _audit_hard2_chain(ans: str, der: str) -> Tuple[Optional[str], List[str], bool]:
    """Replay stage-2 and S2 seal in draft derivation.

    Returns (suspect_reason_or_None, verified_notes, chain_verified).
    """
    notes: List[str] = []
    chain_ok = False
    # S2 seal: 三阶段：封签输入=...，密钥=... → S2:...
    sm = re.search(
        r"封签输入=(.+?)，密钥=([A-Za-z0-9_]+)\s*→\s*(S2:[A-Z0-9+/]+:\d+)", der
    )
    if sm:
        seal_in, key, stated = sm.group(1).strip(), sm.group(2), sm.group(3).strip()
        calc = _s2_seal(seal_in, key)
        if calc != stated:
            return (
                f"S2 seal recompute mismatch: input={seal_in!r} key={key} "
                f"calc={calc} != draft={stated}",
                notes,
                False,
            )
        if calc != ans:
            return (
                f"S2 seal mismatch vs answer: calc={calc} != answer={ans}",
                notes,
                False,
            )
        notes.append("S2 seal recomputed ok")
        chain_ok = True
    # v2 audit arithmetic
    vm = re.search(r"v2\s*审计：\s*(.+?)\s*=\s*(-?\d+(?:\.\d+)?)\s*→\s*(-?\d+(?:\.\d+)?)", der)
    if vm:
        expr, stated_raw, rounded = vm.group(1), float(vm.group(2)), vm.group(3)
        val = _safe_arith(expr)
        if val is not None:
            if abs(val - stated_raw) > 0.02 or abs(round(val, 2) - float(rounded)) > 0.02:
                return (
                    f"v2 audit arithmetic mismatch: {expr}={val:g} != {stated_raw}→{rounded}",
                    notes,
                    False,
                )
            if sm and rounded not in sm.group(1):
                return (
                    f"v2 result {rounded} not found in S2 seal input {sm.group(1)!r}",
                    notes,
                    False,
                )
            notes.append("v2 audit arithmetic ok")
    # F2 checksum
    fm = re.search(
        r"v1\s*原答案=(.+?)[；;]\s*F2\s*校验位=(\d)[；;]\s*最终=(H2\|.+?\|(\d))", der
    )
    if fm:
        v1, stated_c, final, final_c = fm.group(1), fm.group(2), fm.group(3), fm.group(4)
        calc_c = _f2_checksum(v1)
        expected = f"H2|{v1}|{calc_c}"
        if stated_c != calc_c or final_c != calc_c or final != expected:
            return (
                f"F2 checksum mismatch: v1={v1!r} calc={calc_c} draft={stated_c}/{final}",
                notes,
                False,
            )
        if sm and final != sm.group(1):
            return (f"F2 final {final!r} != seal input {sm.group(1)!r}", notes, False)
        notes.append("F2 checksum ok")
    # L2 layer rules (vigenere / atbash)
    lm = re.search(
        r"v1\s*明文=(.+?)[；;]\s*层规则\s+([^→]+?)\s*→\s*L2\s*答案=(.+?)(?:\s*$|。)", der, re.S
    )
    if lm:
        v1, rule, l2 = lm.group(1).strip(), lm.group(2).strip(), lm.group(3).strip()
        if "vigenere" in rule.lower():
            km = re.search(r"key['\"]?\s*[:：]\s*['\"]?([A-Za-z]+)", rule)
            if km:
                calc = _vigenere(v1, km.group(1))
                if calc != l2:
                    return (f"layer vigenere mismatch: calc={calc} != draft={l2}", notes, False)
                if sm and l2 != sm.group(1):
                    return (f"layer output {l2!r} != seal input {sm.group(1)!r}", notes, False)
                notes.append("vigenere layer ok")
        elif "atbash" in rule.lower():
            calc = _atbash(v1)
            if calc != l2:
                return (f"layer atbash mismatch: calc={calc} != draft={l2}", notes, False)
            if sm and l2 != sm.group(1):
                return (f"layer output {l2!r} != seal input {sm.group(1)!r}", notes, False)
            notes.append("atbash layer ok")
    # base v1 anchor check: extract v1 original answer and compare with pre-stage text
    v1m = re.search(r"v1\s*(?:原答案|明文)=(.+?)(?:[；;]|。|\s*二阶段)", der)
    if v1m:
        v1 = v1m.group(1).strip().strip("`")
        base = der.split("二阶段")[0]
        nums = re.findall(r"-?\d+(?:\.\d+)?", v1.replace(",", ""))
        if len(nums) == 1 and re.fullmatch(r"-?\d+(?:\.\d+)?", v1.replace(",", "")):
            val = float(v1)
            base_nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", base)]
            if base_nums and not any(abs(b - val) <= 0.051 or abs(round(b, 2) - val) <= 0.051 for b in base_nums):
                return (f"base derivation numbers do not contain v1={v1}", notes, False)
            notes.append("base v1 anchor ok")
        else:
            if base and v1 and _norm_text(v1) not in _norm_text(base) and not all(
                tok in base for tok in re.findall(r"[A-Za-z0-9]+", v1)
            ):
                # only flag when derivation claims a final textual value absent from base
                pass
            notes.append("base textual anchor noted")
    return (None, notes, chain_ok)


def audit_task(
    task: Dict[str, Any], ans_row: Optional[Dict[str, Any]], draft: Optional[Dict[str, Any]]
) -> Dict[str, Any]:
    tid = str(task.get("id") or "")
    ans_json = str((ans_row or {}).get("answer") or "").strip()
    if not draft or draft.get("answer") is None:
        return {
            "id": tid,
            "category": task.get("category"),
            "label": task.get("difficulty"),
            "answer": ans_json,
            "verdict": "unverifiable",
            "reason": "draft section missing or unparseable",
        }
    der = str(draft.get("derivation") or "")
    ans_draft = str(draft.get("answer") or "").strip()
    tol = float(draft.get("tolerance") or 0.0)
    base = {
        "id": tid,
        "category": task.get("category"),
        "label": task.get("difficulty"),
        "answer": ans_json,
        "draft_answer": ans_draft,
        "grader": draft.get("grader"),
        "tolerance": draft.get("tolerance"),
        "verdict": "unverifiable",
        "reason": "",
    }
    if not ans_json:
        base["verdict"] = "suspect" if ans_draft else "unverifiable"
        base["reason"] = "answer missing in answers.jsonl"
        return base
    if ans_draft and ans_json != ans_draft:
        base["verdict"] = "suspect"
        base["reason"] = f"answers.jsonl answer {ans_json!r} != draft answer {ans_draft!r}"
        return base

    # 1) table roster/meters generic recompute (hard1 h_t05 / hard2 h2_t05)
    is_sealed = ans_json.startswith("S2:")
    table_answer = ans_json
    if is_sealed:
        v1m_tbl = re.search(r"v1\s*原答案=(-?\d+(?:\.\d+)?)", der)
        if v1m_tbl:
            table_answer = v1m_tbl.group(1)
    tbl = _check_roster_meters(task, table_answer)
    if tbl:
        if tbl[0] == "suspect":
            base["verdict"] = "suspect"
            base["reason"] = tbl[1]
            return base
        base.setdefault("notes", []).append(tbl[1])

    # 2) hard2 multi-stage replay
    if is_sealed:
        reason, notes, chain_ok = _audit_hard2_chain(ans_json, der)
        if reason:
            base["verdict"] = "suspect"
            base["reason"] = reason
            return base
        base.setdefault("notes", []).extend(notes)
        if chain_ok:
            base["verdict"] = "ok"
            base["reason"] = "; ".join(notes) or "stage-2/S2 chain recomputed consistent"
            # textual reversal contradiction still checked below for hard2 base text
        else:
            base["reason"] = "numbered/table answer without an automatic replayable chain"

    # 3) textual self-contradiction: "逐词反转得 X" while X equals the pre-reversal phrase
    rm = re.search(r"加密\s+([A-Z][A-Z ]*?)\s*→", der)
    rev = re.search(r"(?:逐词|每个单词|单词内部字母)\s*(?:反转|逆序)[^。；;]*?得\s*([A-Z][A-Z ]+)", der)
    if rm and rev:
        pre = rm.group(1).strip()
        got = rev.group(1).strip()
        if _norm_text(got) == _norm_text(pre) and _norm_text(_reverse_words(pre)) != _norm_text(pre):
            base["verdict"] = "suspect"
            base["reason"] = (
                f"text contradiction: derivation says reverse each word, but answer "
                f"{got!r} equals pre-reversal {pre!r} (reverse_words={_reverse_words(pre)!r})"
            )
            return base
        if base["verdict"] != "ok":
            base["verdict"] = "ok"
            base["reason"] = "text reversal derivation consistent"
            return base

    # 4) numeric arithmetic check
    is_num = draft.get("grader") == "numeric" or bool(
        re.fullmatch(r"-?\d+(?:\.\d+)?%?", ans_json.strip())
    )
    if is_num:
        if base["verdict"] == "ok":
            return base
        bad = _check_arithmetic(der, tol)
        if bad:
            base["verdict"] = "suspect"
            base["reason"] = bad
            return base
        try:
            av = float(ans_json.strip().rstrip("%"))
        except ValueError:
            av = None
        targets: List[float] = []
        has_explicit = False

        def add_token(tok: str) -> None:
            nonlocal has_explicit
            tok = tok.strip()
            if "/" in tok:
                v = _safe_arith(tok)
                if v is not None:
                    targets.append(v)
            else:
                try:
                    targets.append(float(tok))
                except ValueError:
                    pass

        for em in re.finditer(r"=\s*(-?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)", der):
            has_explicit = True
            add_token(em.group(1))
        for am in re.finditer(r"→\s*(-?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)", der):
            has_explicit = True
            add_token(am.group(1))
        for km in re.finditer(
            r"(?:合计|均值|平均|最高|最低|最终|答案|为|得|=)\s*[:：]?\s*(-?\d+(?:\.\d+)?)",
            der,
        ):
            add_token(km.group(1))
        if has_explicit and not targets:
            nums = [float(x) for x in _NUM_RE.findall(der)]
            if nums:
                targets = [nums[-1]]
        near = av is not None and any(
            abs(t - av) <= max(tol, 0.011) or abs(round(t, 2) - av) <= max(tol, 0.011)
            for t in targets
        )
        if near:
            base["verdict"] = "ok"
            base["reason"] = f"numeric answer matches rounded arithmetic/arrow result in draft (targets={targets[:6]})"
        elif has_explicit and targets:
            base["verdict"] = "suspect"
            base["reason"] = f"numeric answer {ans_json} does not match draft arithmetic result(s) {targets[:6]}"
        else:
            base["verdict"] = "unverifiable"
            base["reason"] = "numeric answer not reproduced by simple draft arithmetic"
        return base

    # 5) exact text: check derivation mentions normalized answer tokens
    if base["verdict"] == "ok":
        return base
    ans_n = _norm_text(ans_json)
    der_n = _norm_text(der)
    tokens = [tok for tok in re.findall(r"[A-Za-z0-9_\-]+", ans_n) if tok]
    if ans_n and ans_n in der_n:
        base["verdict"] = "ok"
        base["reason"] = "normalized exact answer appears in draft derivation (no contradiction found)"
    elif tokens and all(tok in der_n for tok in tokens):
        base["verdict"] = "ok"
        base["reason"] = "all answer tokens appear in draft derivation (no contradiction found)"
    elif "→" in der and re.search(r"→\s*`?" + re.escape(ans_json) + r"`?", der):
        base["verdict"] = "ok"
        base["reason"] = "answer matches derivation final arrow value"
    else:
        base["verdict"] = "unverifiable"
        base["reason"] = "text answer not directly present in derivation; manual review"
    return base


def audit_set(
    tasks_path: Path,
    answers_path: Path,
    draft_path: Path,
    name: str,
) -> Dict[str, Any]:
    tasks = parse_jsonl(tasks_path)
    answers = {str(r.get("id")): r for r in parse_jsonl(answers_path)}
    drafts = parse_draft(draft_path)
    rows = [audit_task(t, answers.get(str(t.get("id"))), drafts.get(str(t.get("id")))) for t in tasks]
    counts = {"ok": 0, "suspect": 0, "unverifiable": 0}
    for r in rows:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    return {
        "set": name,
        "tasks": str(tasks_path),
        "answers": str(answers_path),
        "draft": str(draft_path),
        "n": len(rows),
        "counts": counts,
        "suspect_ids": [r["id"] for r in rows if r["verdict"] == "suspect"],
        "unverifiable_ids": [r["id"] for r in rows if r["verdict"] == "unverifiable"],
        "items": rows,
    }


def render_markdown(report: Dict[str, Any]) -> str:
    c = report["counts"]
    lines = [
        f"# Answer audit: {report['set']}",
        "",
        f"- generated_at: {report.get('generated_at', '')}",
        f"- n: {report['n']}",
        f"- verdicts: ok={c.get('ok', 0)} / suspect={c.get('suspect', 0)} / unverifiable={c.get('unverifiable', 0)}",
        f"- suspect_ids: {', '.join(report.get('suspect_ids') or []) or '(none)'}",
        f"- unverifiable_ids: {', '.join(report.get('unverifiable_ids') or []) or '(none)'}",
        "",
        "| id | category | label | answer | verdict | reason |",
        "|---|---|---|---|---|---|",
    ]
    for r in report["items"]:
        ans = str(r.get("answer", "")).replace("|", "\\|")
        if len(ans) > 48:
            ans = ans[:45] + "..."
        reason = str(r.get("reason", "")).replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| {r['id']} | {r.get('category','')} | {r.get('label','')} | `{ans}` | **{r['verdict']}** | {reason} |"
        )
    if c.get("suspect", 0) > 2:
        lines += [
            "",
            f"> **建议**：suspect 数 {c['suspect']} > 2，建议在 hard-v3 中复核/排除 suspect_ids 后再用于 A/B。",
        ]
    return "\n".join(lines) + "\n"


def run(
    tasks_path: Path,
    answers_path: Path,
    draft_path: Path,
    name: str,
    out_dir: Path = DEFAULT_OUT_DIR,
    timestamp: Optional[str] = None,
) -> Tuple[Path, Path, Dict[str, Any]]:
    report = audit_set(tasks_path, answers_path, draft_path, name)
    ts = timestamp or time.strftime("%Y%m%d_%H%M%S")
    report["generated_at"] = ts
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"answer_audit_{name}_{ts}.json"
    md_path = out_dir / f"answer_audit_{name}_{ts}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return md_path, json_path, report


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Audit benchmark answers against draft derivations.")
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--answers", required=True)
    ap.add_argument("--draft", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    ap.add_argument("--timestamp", default="")
    args = ap.parse_args(argv)
    md, js, rep = run(
        Path(args.tasks),
        Path(args.answers),
        Path(args.draft),
        args.name,
        Path(args.out_dir),
        args.timestamp or None,
    )
    print(f"wrote {md}")
    print(f"wrote {js}")
    print(json.dumps({"set": rep["set"], "n": rep["n"], "counts": rep["counts"], "suspect_ids": rep["suspect_ids"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())