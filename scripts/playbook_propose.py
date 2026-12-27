"""Generate generic playbook improvement proposals from failure_miner output (Phase 5 T15).

Hard rules enforced here:
* only touch ``skills/*/playbook.md`` and the synced five fields of
  ``skills/*/skill.json``;
* drafts must pass ``scripts/skill_lint.py``;
* proposal text and drafts never contain concrete task ids, answers or entity
  names, and never add single-question clauses.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import skill_lint  # noqa: E402

DEFAULT_SKILLS_DIR = REPO_ROOT / "skills"
DEFAULT_PROPOSAL_DIR = REPO_ROOT / "docs" / "experiments" / "proposals"

_TASK_ID_RE = re.compile(r"\b(?:h2?_[a-z]\d+|h_[a-z]\d+|t\d{2}|q\d{2})\b", re.I)
_FORBIDDEN_DRAFT_RE = re.compile(
    r"(?:正确答案|标准答案|答案是|答案\s*[:：]\s*\S)", re.I
)


def _format_family_target(categories: Dict[str, Any]) -> str:
    crypto = int((categories or {}).get("crypto", 0))
    total = sum(int(v) for v in (categories or {}).values())
    return "crypto_cipher" if total and crypto * 2 >= total else "table_ranking"


def _choose_target(miner: Dict[str, Any]) -> Tuple[str, str, str, str]:
    """Pick (skill, reason, step_text, anti_pattern_text) from miner evidence."""
    agg = miner.get("aggregate") or {}
    features = dict(agg.get("top_features") or [])
    counts = dict(agg.get("failure_counts") or {})
    subtypes = dict(agg.get("wrong_answer_subtypes") or {})
    subtype_cats = dict(agg.get("wrong_answer_subtype_categories") or {})
    classified = sum(
        int(subtypes.get(k, 0))
        for k in ("format_whitespace", "format", "unit", "multi_field", "numeric", "reasoning")
    )
    ws_cnt = int(subtypes.get("format_whitespace", 0))
    fmt_cnt = int(subtypes.get("format", 0))
    format_family = ws_cnt + fmt_cnt
    other_max = max(
        int(subtypes.get(k, 0)) for k in ("unit", "multi_field", "numeric", "reasoning")
    )
    if classified >= 2 and format_family > 0 and format_family >= other_max:
        cats: Dict[str, int] = {}
        for k in ("format_whitespace", "format"):
            for cat, cnt in (subtype_cats.get(k) or {}).items():
                cats[cat] = cats.get(cat, 0) + int(cnt)
        skill = _format_family_target(cats)
        step = (
            "Before submitting the final answer, emit only the requested answer string: strip Python "
            "bytes/quote wrappers and explanatory prose, keep exactly the spacing/case/format wording "
            "required by the task (including single spaces between words), and verify the final string "
            "with a small assertion against the requested shape."
        )
        anti = (
            "- Do not return a Python repr, an explanatory sentence, extra wrapper text, or missing/spaced-out "
            "words instead of the exact final answer string requested."
        )
        reason = (
            f"wrong_answer format family: whitespace={ws_cnt}, format={fmt_cnt}, "
            f"format_family={format_family}/{classified} classified wrong answers"
        )
        return skill, reason, step, anti
    tool_or_sandbox = int(features.get("mode:sandbox_blocked", 0)) + sum(
        int(v) for k, v in features.items() if k.startswith("tool:")
    )
    format_cnt = int(features.get("mode:format_whitespace", 0))
    refusal_cnt = int(counts.get("model_refusal", 0)) + int(features.get("refusal", 0))
    retrieval_cnt = int(counts.get("retrieval_miss", 0))

    if tool_or_sandbox > 0 and tool_or_sandbox >= max(format_cnt, refusal_cnt, retrieval_cnt):
        step = (
            "When a sandboxed command or tool call fails, do not copy the error text as the answer; "
            "instead switch to a minimal standard-library Python script under the workspace, keep paths relative, "
            "avoid disallowed shell/network operations, and rerun to confirm the saved output before answering."
        )
        anti = (
            "- Do not paste sandbox/permission/tool error messages as the final answer, and do not retry the "
            "same blocked command unchanged; simplify to a safe standalone computation instead."
        )
        reason = (
            f"sandbox/tool failure signals: sandbox_blocked={features.get('mode:sandbox_blocked', 0)}, "
            f"tool failures={sum(int(v) for k, v in features.items() if k.startswith('tool:'))}"
        )
        return "programming_solver", reason, step, anti
    if refusal_cnt > 0 and refusal_cnt >= max(format_cnt, retrieval_cnt):
        step = (
            "Before returning an uncertain answer, re-check the saved evidence files and extract the "
            "requested field; only report uncertainty when the evidence is genuinely missing or contradictory, "
            "and otherwise give the verified value in the requested format."
        )
        anti = (
            "- Do not return a generic refusal when saved evidence exists; locate the exact supporting snippet "
            "and answer from it before using fallback wording."
        )
        reason = f"refusal/fallback signals: model_refusal={counts.get('model_refusal', 0)}"
        return "web_research", reason, step, anti
    if format_cnt > 0:
        step = (
            "Before submitting, re-read the required output shape and check spacing, punctuation, units and "
            "number formatting with a small formatting assertion in code."
        )
        anti = (
            "- Do not guess the output format from memory; verify the requested delimiters, spacing and "
            "rounding against the task wording before submitting."
        )
        reason = f"format/whitespace signals: format_whitespace={format_cnt}"
        return "table_ranking", reason, step, anti
    if retrieval_cnt > 0:
        step = (
            "After a missing-evidence or retrieval failure, inspect the saved pages/files again, try an "
            "alternate authoritative source, and cross-check the extracted value before answering."
        )
        anti = (
            "- Do not answer from a single incomplete snippet when retrieval missed; verify against another "
            "authoritative saved source or report the gap explicitly."
        )
        reason = f"retrieval failure signals: retrieval_miss={retrieval_cnt}"
        return "web_research", reason, step, anti
    step = (
        "Before submitting a computed result, independently recompute it with a second formula or check "
        "and compare both outputs before answering."
    )
    anti = (
        "- Do not trust a single calculation pass without an independent cross-check of units, bounds and rounding."
    )
    reason = f"generic wrong-answer signals: wrong_answer={counts.get('wrong_answer', 0)}"
    return "table_ranking", reason, step, anti


def _append_to_section(text: str, section: str, item: str, numbered: bool = False) -> str:
    lines = text.splitlines()
    header = f"## {section}"
    try:
        start = next(i for i, l in enumerate(lines) if l.strip() == header)
    except StopIteration:
        raise ValueError(f"missing section {header}")
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if re.match(r"^##\s+", lines[i]):
            end = i
            break
    body_end = end
    while body_end > start + 1 and not lines[body_end - 1].strip():
        body_end -= 1
    if numbered:
        existing = [l for l in lines[start + 1:body_end] if re.match(r"^\s*\d+\.", l)]
        new_line = f"{len(existing) + 1}. {item}"
    else:
        new_line = f"- {item}"
    new_lines = lines[:body_end] + [new_line] + lines[body_end:]
    return "\n".join(new_lines).rstrip() + "\n"


def build_draft(playbook_text: str, section: str, item: str, numbered: bool = False) -> str:
    return _append_to_section(playbook_text, section, item, numbered=numbered)


def sync_skill_json(skill_json_text: str, draft_playbook: str) -> str:
    meta = json.loads(skill_json_text)
    sections = skill_lint.parse_sections(draft_playbook)
    for field in ("when_to_use", "completion_criteria", "exit_criteria", "anti_patterns"):
        if field in sections:
            meta[field] = sections[field]
    return json.dumps(meta, ensure_ascii=False, indent=2) + "\n"


def validate_draft(
    skill_dir: Path,
    draft_text: str,
    extra_blacklist: Optional[Dict[str, str]] = None,
) -> List[str]:
    """Validate a draft playbook against skill_lint and proposal hard rules."""
    errors: List[str] = []
    if _TASK_ID_RE.search(draft_text):
        errors.append("draft mentions a concrete task/question id (forbidden)")
    if _FORBIDDEN_DRAFT_RE.search(draft_text):
        errors.append("draft contains concrete answer wording (forbidden)")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / skill_dir.name
        tmp.mkdir(parents=True, exist_ok=True)
        shutil.copy2(skill_dir / "skill.json", tmp / "skill.json")
        (tmp / "playbook.md").write_text(draft_text, encoding="utf-8")
        # Sync skill.json fields for lint so only content rules matter.
        (tmp / "skill.json").write_text(
            sync_skill_json((skill_dir / "skill.json").read_text(encoding="utf-8"), draft_text),
            encoding="utf-8",
        )
        bl = skill_lint.load_blacklist()
        if extra_blacklist:
            bl.update(extra_blacklist)
        errors.extend(skill_lint.lint_playbook_dir(tmp, bl))
    return errors


def _next_index(out_dir: Path) -> int:
    if not out_dir.is_dir():
        return 1
    nums = []
    for p in out_dir.glob("[0-9][0-9]_*.md"):
        m = re.match(r"^(\d+)_", p.name)
        if m:
            nums.append(int(m.group(1)))
    return (max(nums) + 1) if nums else 1


def generate(
    miner_path: Path,
    skills_dir: Path = DEFAULT_SKILLS_DIR,
    out_dir: Path = DEFAULT_PROPOSAL_DIR,
    name: str = "",
    index: Optional[int] = None,
    timestamp: Optional[str] = None,
    apply_skill: bool = False,
) -> Dict[str, Any]:
    miner = json.loads(Path(miner_path).read_text(encoding="utf-8"))
    skill_name, reason, step, anti = _choose_target(miner)
    skill_dir = Path(skills_dir) / skill_name
    if not (skill_dir / "playbook.md").is_file():
        raise FileNotFoundError(f"missing playbook for target skill {skill_name}")
    playbook_text = (skill_dir / "playbook.md").read_text(encoding="utf-8")
    draft = build_draft(playbook_text, "steps", step, numbered=True)
    draft = build_draft(draft, "anti_patterns", anti.lstrip("- "), numbered=False)
    errors = validate_draft(skill_dir, draft)
    if errors:
        raise ValueError("draft failed validation: " + "; ".join(errors))
    ts = timestamp or time.strftime("%Y%m%d_%H%M%S")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    nn = index if index is not None else _next_index(out_dir)
    slug = name.strip().lower().replace(" ", "_") or f"{skill_name}_sandbox_tool_guard"
    slug = re.sub(r"[^a-z0-9_\-]", "_", slug)
    prefix = f"{nn:02d}_{slug}"
    proposal_path = out_dir / f"{prefix}.md"
    draft_path = out_dir / f"{prefix}_playbook.md"
    draft_path.write_text(draft, encoding="utf-8")

    agg = miner.get("aggregate") or {}
    counts = agg.get("failure_counts") or {}
    features = dict(agg.get("top_features") or [])
    runs = miner.get("runs") or []
    run_lines = []
    for r in runs:
        nz = ", ".join(f"{k}={v}" for k, v in (r.get("failure_counts") or {}).items() if v) or "none"
        run_lines.append(
            f"- {r.get('label')}: n={r.get('n')}, failed={r.get('failed')}, "
            f"success={float(r.get('success_rate') or 0)*100:.2f}%, failures={nz}"
        )
    feature_lines = ", ".join(f"`{k}`={v}" for k, v in list(features.items())[:10]) or "none"
    proposal = f"""# Proposal {nn:02d}: {skill_name} playbook update

- generated_at: {ts}
- source miner: `{Path(miner_path).as_posix()}`
- target skill: `skills/{skill_name}/playbook.md` + synced five fields of `skills/{skill_name}/skill.json`
- target sections: `## steps` (append 1 generic step), `## anti_patterns` (append 1 generic anti-pattern)

## Evidence (from failure_miner)

- aggregate: runs={agg.get('runs')}, tasks={agg.get('tasks')}, passed={agg.get('passed')}, failed={agg.get('failed')}
- failure counts: {json.dumps(counts, ensure_ascii=False)}
- top features: {feature_lines}
- selection rationale: {reason}

Per-run evidence:
{chr(10).join(run_lines)}

## Proposed change (which section, what text)

Append to `## steps`:
> {step}

Append to `## anti_patterns`:
> {anti}

## Expected impact

- Addresses recurring {reason} across the evaluated runs without referencing any specific task, entity or answer.
- No new dependency and no change to prompts outside the skill playbook/synced fields.
- Validation chain required before adoption: `skill_lint`; `evals/run_eval.py` replay 11/11; heldout + OOD A/B
  under the updated decision rule: rollback if `--repeat 2` mean drop >0.5pt, OR single-run drop >1 task
  (>0.83pt at n=120) with OOD not improving/dropping; a single-run 1-task difference requires one
  `--repeat` rerun before adjudication.
- Adoption gate (updated 2026-12-27): adopt only when results do not regress AND either (a) a measurable
  gain is observed on heldout/OOD or another tracked metric, or (b) a risk rationale is written down and
  the decision is tagged `[observe]` for next-round recheck. A zero-gain adopt (for example ties only)
  MUST be marked `[observe]` and added to the "Next-round review checklist"; otherwise it is not adopted.

## Adoption decision template

- Decision: `adopt` | `adopt [observe]` | `reject (rollback)`
- Evidence of no-regression: <heldout/OOD deltas and replay/lint>
- Gain or risk rationale: <measurable gain, or why the change is still safe despite 0 gain>
- If `[observe]`: add an item to the "Next-round review checklist" below (recheck metric + rollback condition).

## Next-round review checklist

- [ ] Every `[observe]` proposal re-run on heldout/OOD (or the metric named in its rationale) and marked
  keep/rollback in the proposal log table.

## Draft playbook

See `{draft_path.name}` (validated by `scripts/skill_lint.py`).
"""
    proposal_path.write_text(proposal, encoding="utf-8")
    result: Dict[str, Any] = {
        "proposal_path": str(proposal_path),
        "draft_playbook_path": str(draft_path),
        "target_skill": skill_name,
        "target_skill_dir": str(skill_dir),
        "index": nn,
        "applied": False,
        "validation": "ok",
        "sections": ["steps", "anti_patterns"],
        "reason": reason,
    }
    if apply_skill:
        # Only write playbook.md and the synced five fields in skill.json.
        (skill_dir / "playbook.md").write_text(draft, encoding="utf-8")
        meta = json.loads((skill_dir / "skill.json").read_text(encoding="utf-8"))
        sections = skill_lint.parse_sections(draft)
        for field in ("when_to_use", "completion_criteria", "exit_criteria", "anti_patterns"):
            if field in sections:
                meta[field] = sections[field]
        (skill_dir / "skill.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        post_errors = skill_lint.lint_playbook_dir(skill_dir, skill_lint.load_blacklist())
        if post_errors:
            raise ValueError("post-apply lint failed: " + "; ".join(post_errors))
        result["applied"] = True
    return result


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Generate a playbook proposal from failure_miner output.")
    ap.add_argument("--miner", required=True, help="failure_miner JSON path")
    ap.add_argument("--skills-dir", default=str(DEFAULT_SKILLS_DIR))
    ap.add_argument("--out-dir", default=str(DEFAULT_PROPOSAL_DIR))
    ap.add_argument("--name", default="")
    ap.add_argument("--index", type=int, default=None)
    ap.add_argument("--timestamp", default="")
    ap.add_argument("--apply", action="store_true", help="apply draft to the target skill (A/B test)")
    args = ap.parse_args(argv)
    res = generate(
        Path(args.miner),
        Path(args.skills_dir),
        Path(args.out_dir),
        name=args.name,
        index=args.index,
        timestamp=args.timestamp or None,
        apply_skill=args.apply,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())