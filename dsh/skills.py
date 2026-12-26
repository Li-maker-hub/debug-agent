"""Skill plugin registry, prompt index and on-demand playbook loading."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import log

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
