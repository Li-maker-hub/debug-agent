"""Research loop, tool-call dispatch, compression and finalization state machine."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .agent_contract import (
    derive_output_contract,
    task_requires_tool,
)
from .memory import WorkingMemory

from .config import settings, _probe_local_tool_status, log
from .decision import (
    DecisionRecorder,
)
from .model import (
    call_model,
    discover_model,
    record_llm_call,
    sanitize_error,
)
from .prompts import (
    SAMPLE_JUDGE_PROMPT,
    SYSTEM_PROMPT,
)
from .plan_verify import (
    aggregate_model_usage,
    majority_choice,
    model_route,
    parse_judge_choice,
    resolve_sample_count,
)
from .skills import (
    SKILL_REGISTRY,
    _has_visual_attachment,
    attachment_prompt_block,
    skills_prompt_block,
)
from .tools import TOOLS, ToolExecutor
from .trace import TraceWriter, make_external_trace_path

from .state import RunState as RunState
from .phases.plan import PlanPhaseMixin
from .phases.research import (
    ResearchPhaseMixin,
    parse_dsml_tool_calls as parse_dsml_tool_calls,
    parse_tool_arguments as parse_tool_arguments,
    execute_tool_calls as execute_tool_calls,
    collapse_old_tool_messages as collapse_old_tool_messages,
    trim_messages as trim_messages,
)
from .phases.verify import VerifyPhaseMixin
from .phases.finalize import FinalizePhaseMixin
from .phases.gate import GatePhaseMixin


class AgentLoop(PlanPhaseMixin, ResearchPhaseMixin, VerifyPhaseMixin, FinalizePhaseMixin, GatePhaseMixin):
    """Research loop + finalizer coordinator using explicit RunState."""

    def __init__(self, base_url: str, key: str, prompt: str) -> None:
        root = Path.cwd().resolve()
        trace_path = make_external_trace_path(settings.trace_name)
        trace = TraceWriter(trace_path)
        executor = ToolExecutor(root)
        self.base_url = base_url
        self.key = key
        self.state = RunState(
            base_url=base_url,
            key=key,
            prompt=prompt,
            root=root,
            trace_path=trace_path,
            trace=trace,
            executor=executor,
        )
        self._initial_file_snapshot: Dict[str, Tuple[int, int]] = _snapshot_workspace_files(root)


    def prepare(self) -> None:
        st = self.state
        base_model = discover_model(self.base_url, self.key)
        st.base_model = base_model

        st.task_score = DecisionRecorder(st.prompt).score_task()
        label = str(st.task_score.get("label") or "simple")
        st.model_routing = model_route(base_model, label)
        st.model = str(st.model_routing.get("active_model") or base_model)
        log(f"model={st.model} base_model={base_model} cwd={st.root} prompt_len={len(st.prompt)}")
        st.budgets = dict(st.task_score.get("budgets") or {})
        st.effective_max_rounds = max(1, int(st.budgets.get("max_rounds") or settings.max_rounds))
        st.effective_max_web_rounds = max(1, int(st.budgets.get("max_web_rounds") or settings.max_web_rounds))
        round_bonus = int(st.model_routing.get("round_bonus") or 0)
        if round_bonus:
            cap = settings.max_rounds + 12
            st.effective_max_rounds = min(cap, st.effective_max_rounds + round_bonus)
            st.effective_max_web_rounds = min(cap, st.effective_max_web_rounds + round_bonus)
            st.budgets["routed_round_bonus"] = round_bonus
        st.contract = derive_output_contract(st.prompt)
        st.contract_source = "fallback"
        st.contract_resolved = False
        st.contract_skipped = ""
        st.plan = None
        st.plan_source = "disabled"
        st.plan_block = ""
        st.verify_report = {}
        st.reflection_attempts = []
        st.memory = WorkingMemory(st.prompt, st.contract)
        # 原 crypto_cipher/skill.json 的必须工具轮标记因自动路由移除而恒 False；密码类关键词已由 task_requires_tool 覆盖
        st.needs_tool_round = bool(task_requires_tool(st.prompt) or _has_visual_attachment(st.prompt))
        st.tool_round_done = False
        st.today = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d")
        st.skill_block = skills_prompt_block(st.prompt)
        st.tools_for_task = TOOLS
        st.base_system_prompt = SYSTEM_PROMPT.replace("{tool_probe}", _probe_local_tool_status())
        if st.skill_block:
            st.base_system_prompt += "\n\n" + st.skill_block
        att_block = attachment_prompt_block(st.prompt)
        if att_block:
            st.base_system_prompt += "\n\n" + att_block
        # Shared-cwd guard: runner reuses cwd across tasks. Warn (via pinned
        # Constraints, which survive digest budget trimming) when downloads/
        # already holds files from earlier runs so they are not mistaken for
        # this task's inputs. Clean per-task directories see zero change.
        try:
            dl_dir = st.root / "downloads"
            preexisting_dl = 0
            if dl_dir.is_dir():
                for _dp, _dn, _fn in os.walk(dl_dir):
                    preexisting_dl += len(_fn)
                    if preexisting_dl > 500:
                        break
            if preexisting_dl > 0:
                note = (
                    f"downloads/ already has {preexisting_dl}+ files from earlier runs; "
                    "only use fresh web_fetch Saved: paths or prompt attachments for this task"
                )
                if note not in st.memory.constraints:
                    st.memory.constraints.append(note)
        except Exception as exc:
            log(f"downloads preexisting scan skipped: {type(exc).__name__}")
        st.base_system_prompt += f"\nCurrent date: {st.today} (UTC+8)."
        system_prompt = st.base_system_prompt + "\n\n" + st.memory.digest(max_tokens=1300)
        log(f"output_contract={json.dumps(st.contract.to_dict(), ensure_ascii=False)}")
        log(f"skills_loaded={list(SKILL_REGISTRY['playbooks'].keys())} providers={list(SKILL_REGISTRY['providers'].keys())}")
        log(
            "budget_plan=" + json.dumps({
                "complexity": st.task_score.get("label"),
                "budgets": st.budgets,
                "needs_tool_round": st.needs_tool_round,
            }, ensure_ascii=False)
        )
        st.messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": st.prompt},
        ]
        st.trace.add("user", content=st.prompt[:8000])
        log(f"prompt_loaded chars={len(st.prompt)}")


    def run(self, write_debug: bool = True) -> Tuple[str, List[Dict[str, str]], Path, Dict[str, Any]]:
        st = self.state
        time_bonus = float(st.model_routing.get("time_bonus_s") or 0.0)
        st.soft_deadline = settings.started + settings.soft_deadline_seconds + time_bonus
        st.hard_deadline = settings.started + settings.hard_deadline_seconds + time_bonus
        if hasattr(st.executor, "sandbox"):
            st.executor.sandbox.hard_deadline = st.hard_deadline
        try:
            self._resolve_output_contract()
            self._maybe_build_plan()
            for step in range(settings.absolute_max_rounds + 1):
                if not self._run_step(step):
                    break
            self._finalize()
        finally:
            # Bound browser/resource cleanup so a stuck Playwright driver cannot
            # hold up submission past the hard deadline (daemon thread).
            try:
                from .sandbox import run_with_hard_timeout
                run_with_hard_timeout(st.executor.close, 4.0, "executor close")
            except Exception:
                pass
            try:
                st.trace.close()
            except Exception:
                pass
        self._publish_final_trace()
        if write_debug:
            self._copy_debug_artifacts()
        outputs = self._collect_outputs()
        return st.answer, outputs, st.trace_path, st.gate_report


    def _publish_final_trace(self) -> None:
        """Publish completed client trace into task root AFTER the model is done.

        During execution the trace lives outside cwd so `run_python` cannot read
        its own live conversation. After `trace.close()` the model never runs
        tools again, so copying it into `root / <trace_name>` is safe and keeps
        local harness workspace-containment checks and `<hb_result>.trace` happy.
        """
        st = self.state
        safe_name = Path(settings.trace_name or "agent_trace.jsonl").name
        try:
            src = Path(st.trace_path)
            dst = (st.root / safe_name).resolve()
            if src.resolve() != dst and src.is_file():
                tmp_dst = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
                tmp_dst.write_bytes(src.read_bytes())
                os.replace(tmp_dst, dst)
            st.trace_path = dst
            # Publish phase telemetry events alongside trace after run ends so
            # local harnesses reading Path(trace).with_name('agent_events.jsonl')
            # still see them (events_path lived outside cwd during execution).
            events_src = Path(st.trace.events_path)
            events_dst = (st.root / "agent_events.jsonl").resolve()
            if events_src.resolve() != events_dst and events_src.is_file():
                tmp_ev = events_dst.with_name(f".{events_dst.name}.{os.getpid()}.tmp")
                tmp_ev.write_bytes(events_src.read_bytes())
                os.replace(tmp_ev, events_dst)
        except Exception as exc:
            log(f"publish final trace failed: {type(exc).__name__}: {str(exc)[:120]}")


    def _copy_debug_artifacts(self) -> None:
        st = self.state
        debug_dir = os.environ.get("HB_AGENT_DEBUG_DIR")
        if not debug_dir:
            return
        try:
            dbg = Path(debug_dir)
            dbg.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%H%M%S") + "_" + hashlib.sha1((st.prompt + str(time.time())).encode("utf-8", "replace")).hexdigest()[:6]
            (dbg / f"trace_{stamp}.jsonl").write_text(st.trace_path.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
            events_path = getattr(st.trace, "events_path", None)
            if events_path is not None and events_path.exists():
                (dbg / f"events_{stamp}.jsonl").write_text(events_path.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
            store_enabled = st.memory.evidence_store_enabled()
            if store_enabled:
                st.memory.save_evidence_store(dbg / "evidence_store.json")
            evidence_total = len(st.memory.evidence_store_entries())
            evidence_shown = st.memory.evidence_shown()
            if store_enabled and evidence_total and not evidence_shown:
                evidence_shown = min(2, evidence_total)
            (dbg / f"summary_{stamp}.json").write_text(json.dumps({
                "prompt": st.prompt, "answer": st.answer, "contract": st.contract.to_dict(),
                "contract_source": st.contract_source,
                "contract_skipped": st.contract_skipped,
                "task_score": st.task_score, "evidence_count": st.memory.evidence_count(),
                "evidence_total": evidence_total,
                "evidence_shown": evidence_shown,
                "evidence_store_enabled": bool(store_enabled),
                "evidence_store_file": "evidence_store.json" if store_enabled else None,
                "answer_evidence_ids": list(st.gate_report.get("answer_evidence_ids") or []),
                "evidence_coverage": float(st.gate_report.get("evidence_coverage") or 0.0),
                "citation_source": str(st.gate_report.get("citation_source") or "none"),
                "plan": st.plan, "plan_source": st.plan_source,
                "model_routing": st.model_routing,
                "model_usage": aggregate_model_usage(st.llm_calls),
                "verify": st.verify_report,
                "reflection_attempts": st.reflection_attempts,
                "samples": st.samples_report,
                "relevant_evidence_count": st.gate_report.get("relevant_evidence_count"),
                "evidence_report": st.memory.evidence_report(),
                "field_coverage": st.memory.field_evidence_coverage(),
                "candidates": st.memory.candidates, "notes": st.memory.notes,
                "tool_failures": st.memory.tool_failures[-8:],
                "llm_calls": st.llm_calls,
                "llm_summary": {
                    "calls": len(st.llm_calls),
                    "model_call_failures": st.model_failures,
                    "model_unavailable": bool(st.gate_report.get("model_unavailable")),
                    "by_phase": {
                        phase: sum(1 for c in st.llm_calls if c.get("phase") == phase)
                        for phase in dict.fromkeys(str(c.get("phase")) for c in st.llm_calls)
                    },
                    "empty_content_calls": sum(1 for c in st.llm_calls if c.get("empty_content")),
                    "elapsed_ms": sum(int(c.get("elapsed_ms") or 0) for c in st.llm_calls),
                    "prompt_tokens_est": sum(int(c.get("prompt_tokens_est") or 0) for c in st.llm_calls),
                    "provider_prompt_tokens": sum(int(c.get("prompt_tokens") or 0) for c in st.llm_calls),
                    "provider_completion_tokens": sum(int(c.get("completion_tokens") or 0) for c in st.llm_calls),
                },
                "finalization": st.finalization_stats,
                "finalizer_override": bool(st.finalization_stats.get("finalizer_override")),
                "gate": st.gate_report, "trace": str(st.trace_path),
            }, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            log(f"debug copy failed: {type(exc).__name__}: {exc}")


    def _collect_outputs(self) -> List[Dict[str, str]]:
        """Collect deliverable files per official contract: path + short summary.

        Includes files written via write_file/apply_patch AND files created or
        modified by run_python/run_command since task start (baseline snapshot diff).
        Excludes trace/internal files, raw download cache and temp files; caps at
        50 files and 10 MiB raw total so runner upload constraints (100 files /
        12 MiB) are never exceeded.
        """
        st = self.state
        initial = getattr(self, "_initial_file_snapshot", None)
        if initial is None:
            initial = _snapshot_workspace_files(st.root)
        answer_text = str(st.answer or "")

        explicit: List[str] = []
        seen = set()

        def _add_rel(raw_rel: str, allow_downloads: bool = False) -> None:
            try:
                p = Path(raw_rel)
                target = p.resolve() if p.is_absolute() else (st.root / p).resolve()
                target.relative_to(st.root)
            except Exception:
                return
            rel = target.relative_to(st.root).as_posix()
            if rel in seen or _is_excluded_output(rel, allow_downloads=allow_downloads):
                return
            if not allow_downloads and rel.split("/", 1)[0] == "downloads":
                base_name = rel.rsplit("/", 1)[-1]
                if len(base_name) < 6 or base_name not in answer_text:
                    return
            if not target.is_file():
                return
            seen.add(rel)
            explicit.append(rel)

        for rel in st.executor.written_files or []:
            _add_rel(str(rel), allow_downloads=True)

        changed: List[Tuple[float, str]] = []
        try:
            current = _snapshot_workspace_files(st.root)
        except Exception:
            current = {}
        for rel, meta in current.items():
            if rel in seen:
                continue
            prev = initial.get(rel)
            if prev is None or prev != meta:
                changed.append((float(meta[0]), rel))
        changed.sort(key=lambda x: x[0], reverse=True)
        for _, rel in changed:
            _add_rel(rel, allow_downloads=False)

        outputs: List[Dict[str, str]] = []
        total_bytes = 0
        max_total = 10 * 1024 * 1024
        for rel in explicit[:50]:
            target = (st.root / rel).resolve()
            try:
                size = int(target.stat().st_size)
                if total_bytes + size > max_total:
                    continue
                desc = _describe_output_file(target, rel, size)
                outputs.append({"path": rel, "content": desc})
                total_bytes += size
            except Exception as exc:
                log(f"_collect_outputs skip {rel}: {type(exc).__name__}")
                continue
        return outputs


_SKIP_OUTPUT_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache"}


def _snapshot_workspace_files(root: Path) -> Dict[str, Tuple[int, int]]:
    """Map relative posix path -> (mtime_ns, size) with a bounded walk."""
    snap: Dict[str, Tuple[int, int]] = {}
    root_str = str(root)
    for dirpath, dirnames, filenames in os.walk(root_str, topdown=True, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_OUTPUT_DIRS)
        for fn in filenames:
            if len(snap) >= 5000:
                return snap
            full = os.path.join(dirpath, fn)
            try:
                stt = os.stat(full, follow_symlinks=False)
            except OSError:
                continue
            try:
                rel = os.path.relpath(full, root_str).replace("\\", "/")
            except ValueError:
                continue
            snap[rel] = (int(stt.st_mtime_ns), int(stt.st_size))
    return snap


def _is_excluded_output(rel: str, allow_downloads: bool = False) -> bool:
    parts = rel.split("/")
    name = parts[-1]
    if any(part in _SKIP_OUTPUT_DIRS for part in parts):
        return True
    if name in settings.harness_internal_files or name == Path(settings.trace_name).name:
        return True
    if name.startswith(".hb_run_") or name.endswith(".part") or name.endswith(".tmp"):
        return True
    if not allow_downloads and name in ("agent_trace.jsonl", "agent_events.jsonl"):
        return True
    return False


def _describe_output_file(target: Path, rel: str, size: int) -> str:
    """Produce a short non-empty text summary (official 'content' contract)."""
    ext = target.suffix.lower()
    prefix = f"{rel}"
    if ext in (".csv", ".tsv"):
        try:
            raw = target.read_bytes()[:2_000_000]
            txt = raw.decode("utf-8-sig", errors="ignore")
            n_lines = sum(1 for ln in txt.splitlines() if ln.strip())
            rows = max(0, n_lines - 1)
            return f"{prefix}: CSV/TSV table summary, about {rows} data rows, {size} bytes; see file for full data."
        except Exception:
            pass
    if ext in (".txt", ".md", ".json", ".py", ".html", ".htm", ".xml", ".yaml", ".yml") or (size < 512 * 1024 and ext in ("", ".log")):
        try:
            txt = target.read_text(encoding="utf-8", errors="strict")
            lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
            n_lines = len(lines)
            preview = re.sub(r"\s+", " ", lines[0])[:120] if lines else ""
            return f"{prefix}: text file ({n_lines} non-empty lines, {size} bytes). Starts with: {preview!r}"
        except Exception:
            pass
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"):
        try:
            from PIL import Image  # type: ignore
            with Image.open(target) as im:
                return f"{prefix}: image file {im.width}x{im.height}, {size} bytes; full image is in the referenced file."
        except Exception:
            pass
    if ext in (".xlsx", ".xlsm"):
        return f"{prefix}: Excel spreadsheet result file ({size} bytes); full sheet data is in the referenced file."
    if ext == ".pdf":
        return f"{prefix}: PDF result document ({size} bytes); full pages are in the referenced file."
    return f"{prefix}: result file generated during this task ({ext or 'binary'} format, {size} bytes); see the file content."


def _sample_summary(index: int, loop: AgentLoop, elapsed_s: float) -> Dict[str, Any]:
    st = loop.state
    return {
        "index": index,
        "answer": st.answer,
        "gate_ok": bool(st.gate_report.get("ok")),
        "reasons": list(st.gate_report.get("reasons") or []),
        "elapsed_s": round(float(elapsed_s), 3),
        "calls": len(st.llm_calls),
        "tokens_est": sum(int(c.get("prompt_tokens_est") or 0) for c in st.llm_calls),
        "model": st.model,
        "plan_source": st.plan_source,
        "verify_verdict": str((st.verify_report or {}).get("verdict") or ""),
        "corrected_used": bool((st.verify_report or {}).get("corrected_used")),
    }


def _judge_sample_index(
    prompt: str,
    samples: List[Dict[str, Any]],
    loops: List[AgentLoop],
) -> Tuple[Optional[int], Optional[Dict[str, Any]]]:
    """Use a tool-less verifier/judge call to break a no-majority tie."""
    judge_loop = loops[-1]
    st = judge_loop.state
    candidates = []
    for i, sample in enumerate(samples, 1):
        candidates.append(f"{i}. {str(sample.get('answer') or '')[:1200]}")
    digest = st.memory.digest(max_chars=3000, max_tokens=1000) if st.memory else ""
    messages = [
        {"role": "system", "content": SAMPLE_JUDGE_PROMPT},
        {
            "role": "user",
            "content": (
                f"Task:\n{prompt[:4000]}\n\n"
                f"Evidence excerpt:\n{digest}\n\n"
                "Candidates:\n" + "\n".join(candidates)
            ),
        },
    ]
    t0 = time.time()
    try:
        msg = call_model(
            judge_loop.base_url, judge_loop.key, st.model, messages,
            tools=None, tool_choice="none", max_tokens=256, timeout=8.0,
            temperature=0.0, retries=0, deadline=time.time() + 8.0,
        )
    except Exception as exc:
        log(f"sample judge failed: {sanitize_error(str(exc), judge_loop.key)}")
        return None, None
    elapsed_ms = int((time.time() - t0) * 1000)
    rec = record_llm_call(st.llm_calls, "sample_judge", messages, msg, elapsed_ms, 256)
    rec["model"] = st.model
    rec_copy = dict(rec)
    # Keep the judge call out of the temporary list; coordinator attaches it
    # to the selected run's telemetry exactly once.
    st.llm_calls.pop()
    idx = parse_judge_choice(str(msg.get("content") or ""), len(samples))
    return idx, rec_copy


def run_agent(base_url: str, key: str, prompt: str) -> Tuple[str, List[Dict[str, str]], Path, Dict[str, Any]]:
    probe = DecisionRecorder(prompt).score_task()
    sample_count = resolve_sample_count(str(probe.get("label") or "simple"))
    if sample_count <= 1:
        loop = AgentLoop(base_url, key, prompt)
        loop.prepare()
        return loop.run()
    original_started = settings.started
    loops: List[AgentLoop] = []
    samples: List[Dict[str, Any]] = []
    results: List[Tuple[str, List[Dict[str, str]], Path, Dict[str, Any]]] = []
    traces: List[str] = []
    total_t0 = time.time()
    try:
        for idx in range(1, sample_count + 1):
            settings.started = time.time()
            loop = AgentLoop(base_url, key, prompt)
            loop.state.sample_index = idx
            loop.state.sample_total = sample_count
            loop.prepare()
            t0 = time.time()
            result = loop.run(write_debug=False)
            elapsed = time.time() - t0
            loops.append(loop)
            results.append(result)
            samples.append(_sample_summary(idx, loop, elapsed))
            try:
                traces.append(loop.state.trace_path.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                traces.append("")
    finally:
        settings.started = original_started
    selected = 0
    method = "gate_ok_fallback"
    majority = majority_choice(samples)
    judge_rec: Optional[Dict[str, Any]] = None
    if majority is not None:
        selected, method = majority[0], "majority"
    else:
        judged, judge_rec = _judge_sample_index(prompt, samples, loops)
        if judged is not None:
            selected, method = judged, "verifier_judge"
        else:
            ok_indices = [i for i, s in enumerate(samples) if s.get("gate_ok")]
            selected = ok_indices[0] if ok_indices else 0
    selected_loop = loops[selected]
    st = selected_loop.state
    if judge_rec is not None:
        st.llm_calls.append(judge_rec)
    if selected < len(traces) and traces[selected]:
        try:
            st.trace_path.write_text(traces[selected], encoding="utf-8")
        except Exception:
            pass
    samples_report: Dict[str, Any] = {
        "enabled": True,
        "requested": sample_count,
        "count": len(samples),
        "method": method,
        "selected_index": selected + 1,
        "total_elapsed_s": round(time.time() - total_t0, 3),
        "samples": samples,
    }
    for i, sample in enumerate(samples):
        sample["selected"] = i == selected
    st.samples_report = samples_report
    gate = dict(st.gate_report)
    gate["samples"] = samples_report
    st.gate_report = gate
    selected_loop._copy_debug_artifacts()
    answer, outputs, trace_path, _ = results[selected]
    return answer, outputs, trace_path, gate
