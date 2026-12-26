"""Skill plugin registry, prompt index and lightweight semantic routing."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import log
from .textutil import STOPWORDS

SKILLS_DIR = Path(__file__).resolve().parent.parent / "skills"


def load_skills() -> Dict[str, Dict[str, Any]]:
    """Scan skills/*/skill.json. Playbooks add strategy; providers add tools.

    Provider plugins are executable code, so loading enforces a trust boundary:
    manifest must declare trusted=true (unless explicitly overridden), the
    entrypoint must be a .py file inside that skill directory under skills/,
    and code is imported lazily only when the provider is actually called.
    """
    registry: Dict[str, Dict[str, Any]] = {"playbooks": {}, "providers": {}}
    if not SKILLS_DIR.is_dir():
        return registry
    skills_root = SKILLS_DIR.resolve()
    allowlist = {
        x.strip() for x in (os.environ.get("HB_PROVIDER_ALLOWLIST") or "").split(",") if x.strip()
    }
    allow_untrusted = (os.environ.get("HB_ALLOW_UNTRUSTED_PROVIDER_PLUGINS", "0").strip().lower()
                       in ("1", "true", "yes"))

    def _make_lazy_loader(path: Path, func_name: str, provider_name: str) -> Any:
        lock = threading.Lock()
        holder: Dict[str, Any] = {}

        def _call(*args: Any, **kwargs: Any) -> Any:
            if "fn" not in holder:
                with lock:
                    if "fn" not in holder:
                        spec = importlib.util.spec_from_file_location(
                            f"hb_provider_{provider_name}", str(path)
                        )
                        if spec is None or spec.loader is None:
                            raise RuntimeError(f"provider {provider_name}: cannot create import spec")
                        mod = importlib.util.module_from_spec(spec)
                        spec.loader.exec_module(mod)
                        holder["fn"] = getattr(mod, func_name)
            return holder["fn"](*args, **kwargs)

        return _call

    for skill_json in sorted(SKILLS_DIR.glob("*/skill.json")):
        try:
            meta = json.loads(skill_json.read_text(encoding="utf-8"))
            name = str(meta.get("name") or skill_json.parent.name).strip()
            kind = str(meta.get("type") or "playbook")
            if kind == "provider":
                if allowlist and name not in allowlist:
                    log(f"provider skipped by allowlist: {name}")
                    continue
                if not bool(meta.get("trusted")) and not allow_untrusted:
                    log(f"provider skipped: manifest not trusted ({name})")
                    continue
                entry = str(meta.get("entrypoint") or "provider.py:search")
                if ":" not in entry:
                    log(f"provider skipped: bad entrypoint ({name})")
                    continue
                fname, func_name = entry.split(":", 1)
                provider_path = (skill_json.parent / fname).resolve()
                if (
                    skills_root not in provider_path.parents
                    or provider_path.suffix.lower() != ".py"
                    or not provider_path.is_file()
                ):
                    log(f"provider skipped: entrypoint outside skills dir ({name})")
                    continue
                try:
                    if provider_path.stat().st_size > 512 * 1024:
                        log(f"provider skipped: file too large ({name})")
                        continue
                except OSError:
                    continue
                registry["providers"][name] = {
                    "meta": meta,
                    "func": _make_lazy_loader(provider_path, func_name, name),
                    "entrypoint": str(provider_path),
                }
            else:
                prompt_file = (skill_json.parent / str(meta.get("prompt") or "playbook.md")).resolve()
                if skills_root not in prompt_file.parents:
                    log(f"playbook skipped: prompt outside skills dir ({name})")
                    continue
                meta["text"] = prompt_file.read_text(encoding="utf-8") if prompt_file.is_file() else ""
                if meta["text"].strip():
                    registry["playbooks"][name] = meta
        except Exception as exc:
            log(f"skill load failed for {skill_json}: {type(exc).__name__}: {exc}")
    return registry

SKILL_REGISTRY = load_skills()


def _skill_search_text(name: str, meta: Dict[str, Any]) -> str:
    caps = meta.get("capabilities") or []
    if isinstance(caps, str):
        caps = [caps]
    parts = [
        name,
        str(meta.get("description") or ""),
        str(meta.get("when_to_use") or ""),
        " ".join(str(x) for x in caps),
    ]
    return " ".join(p for p in parts if p).strip()


ZH_STOP_TERMS = {
    "多少", "什么", "哪个", "哪些", "怎么", "如何", "是否", "请问", "回答", "解释",
    "输出", "只回", "只输出", "不要", "根据", "以下", "一个", "这个", "那个", "可以",
    "需要", "进行", "问题", "任务", "答案", "结果", "一下", "其中", "以及", "或者",
    "并且", "但是", "如果", "因为", "所以", "已经", "没有", "使用", "通过", "只回答",
    "只返回", "是多少", "有多少", "是什么", "哪一年", "哪一个",
}

ZH_INSTRUCTION_PHRASES = (
    "只输出", "只返回", "只回答", "不要解释", "不要说明", "请简短回答", "请简短",
    "保留空格", "全大写", "不含空格", "并附来源链接", "来源链接", "只输出答案",
    "请根据", "请写出", "只写", "不要加", "不需要解释",
)


def _semantic_terms(text: str) -> set:
    """Language-agnostic lexical features for the lightweight Jev router.

    The router uses skill descriptions/capabilities only (not benchmark-specific
    keyword tables). Long opaque blobs are stripped so a Base64 payload does not
    drown out the natural-language task description.
    """
    text = re.sub(r"[A-Za-z0-9+/=_-]{48,}", " ", str(text or "")).lower()
    # Remove instruction/filler phrases before generating Chinese n-grams so
    # boundary fragments like "要解" (from "不要解释") do not create false
    # lexical matches with unrelated skill descriptions.
    for phrase in sorted(set(ZH_STOP_TERMS) | set(ZH_INSTRUCTION_PHRASES), key=len, reverse=True):
        if len(phrase) >= 2:
            text = text.replace(phrase, " ")
    terms: set = set()
    for word in re.findall(r"[a-z0-9]+", text):
        if len(word) >= 2 and word not in STOPWORDS:
            terms.add(word)
    for chunk in re.findall(r"[\u4e00-\u9fff]+", text):
        if len(chunk) <= 2:
            if chunk not in ZH_STOP_TERMS:
                terms.add(chunk)
        for n in (2, 3):
            if len(chunk) >= n:
                for i in range(len(chunk) - n + 1):
                    term = chunk[i:i + n]
                    if term in ZH_STOP_TERMS:
                        continue
                    if len(term) >= 3 and any(st in term for st in ZH_STOP_TERMS if len(st) >= 2):
                        continue
                    terms.add(term)
    return terms


def _semantic_cosine(prompt_terms: set, doc_text: str) -> float:
    """Weighted query-coverage score (0..1) for the lightweight Jev router.

    Coverage (overlap weight / query weight) is used instead of cosine over the
    full catalog text, because long capability lists would otherwise dilute a
    clear one-or-two-term match below the "none" threshold.
    """
    if not prompt_terms:
        return 0.0
    doc_terms = _semantic_terms(doc_text)
    if not doc_terms:
        return 0.0
    def weight(t: str) -> float:
        return 1.6 if len(t) >= 3 else 1.0
    overlap = prompt_terms & doc_terms
    if not overlap:
        return 0.0
    num = sum(weight(t) for t in overlap)
    den = sum(weight(t) for t in prompt_terms)
    return num / den if den else 0.0


def semantic_choice(
    state_text: str,
    candidates: Dict[str, str],
    max_k: int = 2,
    min_score: float = 0.025,
    min_prob: float = 0.16,
) -> Dict[str, Any]:
    """Jev-style Choice: return calibrated option probabilities for candidates."""
    state_terms = _semantic_terms(state_text)
    raw: Dict[str, float] = {}
    for name, description in candidates.items():
        raw[name] = _semantic_cosine(state_terms, description)
    if not raw:
        return {
            "choice": "none", "routing_score": 0.0, "routing_method": "lexical_coverage",
            "probabilities": {}, "selected": [], "ranked": [],
        }
    # Softmax over candidate lexical-coverage scores. If every candidate is
    # unrelated, return "none" rather than pretending a confident route exists.
    top_raw = max(raw.values())
    if top_raw < min_score:
        return {
            "choice": "none",
            "routing_score": 0.0,
            "routing_method": "lexical_coverage",
            "probabilities": {k: 0.0 for k in raw},
            "selected": [],
            "ranked": sorted(raw.items(), key=lambda kv: (-kv[1], kv[0])),
            "scores": raw,
        }
    # Normalized lexical coverage over candidates with positive coverage.
    # Zero-score candidates receive 0.0 (no softmax tail noise pretending an
    # unrelated skill was probabilistically plausible).
    positive = {k: v for k, v in raw.items() if v >= min_score}
    total = sum(positive.values()) or 1.0
    probs = {k: (positive.get(k, 0.0) / total) for k in raw}
    ranked_names = sorted(raw.keys(), key=lambda k: (-probs[k], -raw[k], k))
    selected: List[str] = []
    for name in ranked_names:
        if len(selected) >= max_k:
            break
        if raw[name] >= min_score and probs[name] >= min_prob:
            selected.append(name)
    return {
        "choice": selected[0] if selected else "none",
        # Honest name: this is the top lexical-coverage score, not a model
        # calibrated confidence. Coverage probabilities are reported separately.
        "routing_score": round(raw[selected[0]], 4) if selected else 0.0,
        "routing_method": "lexical_coverage",
        "probabilities": {k: round(v, 4) for k, v in probs.items()},
        "selected": selected,
        "ranked": [(k, round(v, 4)) for k, v in sorted(raw.items(), key=lambda kv: (-kv[1], kv[0]))[:5]],
        "scores": {k: round(v, 4) for k, v in raw.items()},
    }


def _has_visual_attachment(prompt: str) -> bool:
    """Detect that the user turn carries an image/attachment modality.

    This is an input-modality signal (not a task keyword): when an image is
    present, the text-only attachment playbook should always be active so the
    model does not waste rounds trying to download/OCR pixels.
    """
    p = str(prompt or "")
    return bool(
        re.search(r"!\[[^\]]*\]\([^)]*\)|\[\s*附件\s*\d*|附件\s*[1-9一二三四五六七八九]", p)
    )


def _playbook_choice(prompt: str, max_skills: int = 2) -> Tuple[List[str], Dict[str, Any]]:
    """Return no auto-selected playbook; the system prompt lists a compact skill
    index and the model expands the matching one via ``use_skill(name)``.

    Automatic lexical scoring was removed because zero-score candidates still
    received probability mass and the selected text rarely changed budgets,
    permissions or stopping rules.  The return shape is kept for callers and
    telemetry compatibility.
    """
    playbooks = SKILL_REGISTRY["playbooks"]
    result: Dict[str, Any] = {
        "choice": "none",
        "routing_score": 0.0,
        "routing_method": "on_demand_index",
        "selected": [],
        "probabilities": {},
        "scores": {},
        "reason": "automatic lexical routing disabled; model loads skills on demand with use_skill(name)",
    }
    return [], result

def select_playbooks(prompt: str, max_skills: int = 2) -> List[str]:
    return _playbook_choice(prompt, max_skills)[0]


def skills_prompt_block(prompt: str, chosen: Optional[List[str]] = None) -> str:
    """Return a compact on-demand skill index plus any explicitly chosen text.

    Under the on-demand routing design the model sees one line per skill and
    calls ``use_skill(name)`` to expand the full playbook only when relevant;
    no lexical score is used to inject large playbooks by default.
    """
    playbooks = SKILL_REGISTRY["playbooks"]
    if not playbooks:
        return ""
    parts: List[str] = []
    if chosen:
        parts.append("## Explicitly loaded skill playbooks")
        for name in chosen:
            if name in playbooks:
                parts.append(f"### Skill: {name}\n{playbooks[name].get('text', '').strip()}")
    lines = [
        "## Skill index (load a full playbook on demand with use_skill(name))",
        "Only call use_skill for the skill whose one-line description matches the task (or when the tool phase changes).",
    ]
    for n, m in playbooks.items():
        desc = " ".join(str(m.get("description") or "").split())
        when = " ".join(str(m.get("when_to_use") or "").split())
        one_line = desc + (f" When to use: {when}" if when else "")
        lines.append(f"- {n}: {one_line[:220]}")
    parts.append("\n".join(lines))
    return "\n\n".join(parts)


def session_search_providers() -> List[Dict[str, Any]]:
    return [v for v in SKILL_REGISTRY["providers"].values() if callable(v.get("func"))]
