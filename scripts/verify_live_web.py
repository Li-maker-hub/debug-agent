#!/usr/bin/env python3
"""Build a read-only verification checklist for the live_web draft set.

The script reads ``evals/live_web/tasks.jsonl`` and ``draft_answers.md`` and
writes ``evals/live_web/VERIFY_CHECKLIST.md``.  It never edits answers,
never changes ``manifest.json``, never freezes v1, and never runs a model.
By default it also checks source URL reachability with ``requests``; pass
``--offline`` to skip network checks.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import socket
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LIVE_DIR = REPO_ROOT / "evals" / "live_web"
_HEADING_RE = re.compile(r"^##\s+(lw\d+)\s*(?:[—–-]\s*)?(.*)$")
_BULLET_RE = re.compile(r"^\s*[-*]\s*(?:\*\*)?([^:：]+?)(?:\*\*)?\s*[:：]\s*(.*)$")
_URL_RE = re.compile(r"https?://[^\s;；，。、)）>\]]+")
_IPV4_PATCHED = False


def load_tasks(path: Path) -> List[Dict[str, Any]]:
    tasks: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{lineno}: invalid JSON: {exc}") from exc
            if not isinstance(item, dict) or not str(item.get("id", "")).strip():
                raise ValueError(f"{path}:{lineno}: task is missing id")
            tasks.append(item)
    return tasks


def extract_urls(text: str) -> List[str]:
    urls: List[str] = []
    for raw in _URL_RE.findall(str(text or "")):
        url = raw.rstrip(".,;:!?")
        if url and url not in urls:
            urls.append(url)
    return urls


def parse_draft_answers(text: str) -> Dict[str, Dict[str, Any]]:
    sections: Dict[str, Dict[str, Any]] = {}
    current: Optional[Dict[str, Any]] = None
    for line in str(text or "").splitlines():
        heading = _HEADING_RE.match(line.strip())
        if heading:
            task_id = heading.group(1)
            current = {
                "id": task_id,
                "title": heading.group(2).strip(),
                "answer": "",
                "source_urls": [],
                "evidence": "",
                "steps": "",
            }
            sections[task_id] = current
            continue
        if line.startswith("## "):
            current = None
            continue
        if current is None:
            continue
        bullet = _BULLET_RE.match(line)
        if not bullet:
            continue
        key = bullet.group(1).strip().lower()
        value = bullet.group(2).strip()
        if key.startswith("draft answer"):
            current["answer"] = value
        elif key.startswith("source url"):
            for url in extract_urls(value):
                if url not in current["source_urls"]:
                    current["source_urls"].append(url)
        elif key.startswith("evidence excerpt"):
            current["evidence"] = value
        elif key.startswith("human verification steps"):
            current["steps"] = value
    return sections


def structure_issues(task: Dict[str, Any], section: Optional[Dict[str, Any]]) -> List[str]:
    issues: List[str] = []
    if not str(task.get("prompt", "")).strip():
        issues.append("missing task prompt")
    if section is None:
        issues.append("missing draft section")
        return issues
    if not section.get("answer"):
        issues.append("missing draft answer")
    if not section.get("source_urls"):
        issues.append("missing source URL")
    if len(str(section.get("evidence", "")).strip()) < 10:
        issues.append("missing evidence excerpt")
    if len(str(section.get("steps", "")).strip()) < 10:
        issues.append("missing human verification steps")
    return issues


def _prefer_ipv4() -> None:
    global _IPV4_PATCHED
    if _IPV4_PATCHED:
        return
    original = socket.getaddrinfo

    def ipv4_first(*args: Any, **kwargs: Any) -> Any:
        infos = original(*args, **kwargs)
        return sorted(infos, key=lambda info: 0 if info[0] == socket.AF_INET else 1)

    socket.getaddrinfo = ipv4_first  # type: ignore[assignment]
    _IPV4_PATCHED = True


def _url_result(
    *,
    ok: Optional[bool],
    status: Optional[int],
    final_url: str,
    error: str,
    error_type: str,
    skipped: bool,
) -> Dict[str, Any]:
    return {
        "ok": ok,
        "status": status,
        "final_url": final_url,
        "error": error,
        "error_type": error_type,
        "skipped": skipped,
        "detail": {
            "http_status": status,
            "final_url": final_url,
            "error_type": error_type,
            "error": error,
        },
    }


def check_single_url(url: str, timeout: float) -> Dict[str, Any]:
    try:
        import requests
    except Exception as exc:  # pragma: no cover - requests is a project dependency
        return _url_result(
            ok=False,
            status=None,
            final_url=url,
            error=f"requests unavailable: {exc}",
            error_type="ImportError",
            skipped=False,
        )
    try:
        response = requests.get(
            url,
            timeout=timeout,
            stream=True,
            allow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (compatible; live-web-draft-verifier/1.0)"},
        )
        status = int(response.status_code)
        final_url = str(response.url)
        response.close()
        is_2xx = 200 <= status < 300
        return _url_result(
            ok=is_2xx,
            status=status,
            final_url=final_url,
            error="" if is_2xx else f"HTTP {status}",
            error_type="" if is_2xx else "HTTPStatus",
            skipped=False,
        )
    except Exception as exc:
        return _url_result(
            ok=False,
            status=None,
            final_url=url,
            error=f"{type(exc).__name__}: {exc}",
            error_type=type(exc).__name__,
            skipped=False,
        )


def check_urls(urls: Iterable[str], timeout: float = 10.0, workers: int = 6) -> Dict[str, Dict[str, Any]]:
    unique = list(dict.fromkeys(str(u) for u in urls if str(u).strip()))
    if not unique:
        return {}
    _prefer_ipv4()
    results: Dict[str, Dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(workers, len(unique)))) as pool:
        futures = {pool.submit(check_single_url, url, timeout): url for url in unique}
        for future in concurrent.futures.as_completed(futures):
            url = futures[future]
            try:
                results[url] = future.result()
            except Exception as exc:  # pragma: no cover - defensive
                results[url] = _url_result(
                    ok=False,
                    status=None,
                    final_url=url,
                    error=f"{type(exc).__name__}: {exc}",
                    error_type=type(exc).__name__,
                    skipped=False,
                )
    return results


def _shorten(text: str, limit: int = 110) -> str:
    flat = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1].rstrip() + "…"


def render_checklist(
    tasks: List[Dict[str, Any]],
    sections: Dict[str, Dict[str, Any]],
    url_results: Dict[str, Dict[str, Any]],
    offline: bool,
) -> str:
    task_ids = {str(t.get("id")) for t in tasks}
    all_urls: List[str] = []
    for task in tasks:
        section = sections.get(str(task.get("id")))
        if section:
            all_urls.extend(section.get("source_urls", []))
    all_urls = list(dict.fromkeys(all_urls))

    structural_pass = 0
    reachable = 0
    non_2xx = 0
    checked = 0
    for url in all_urls:
        result = url_results.get(url, {})
        if result.get("skipped"):
            continue
        checked += 1
        if result.get("ok"):
            reachable += 1
        else:
            non_2xx += 1

    lines: List[str] = [
        "# live_web 人工核验清单（draft，未冻结）",
        "",
        "> 本文件由 `scripts/verify_live_web.py` 生成，只做结构预检与来源 URL 可达性检查。",
        "> `evals/live_web/` 仍是 **draft**（`status: draft`、`frozen: false`），未冻结、未跑模型、不计分。",
        "> 主人必须逐题打开来源 URL，核对证据摘录与草案答案，确认后手动勾选；全部确认后才能按 README 冻结 v1。",
        "",
        "## 汇总",
        "",
        f"- 任务数：{len(tasks)}",
        f"- 来源 URL：{len(all_urls)} 条",
    ]
    if offline:
        lines.append("- URL 可达性：已跳过（`--offline`）")
        lines.append("- 主人人工确认：待逐题勾选（0/" + str(len(tasks)) + "）")
    else:
        lines.append(f"- URL 可达性：{reachable}/{checked} 返回 HTTP 2xx；{non_2xx} 条非 2xx / 异常已标 ⚠️ 待主人人工打开确认/替换来源")
        lines.append("- 主人人工确认：待逐题勾选（0/" + str(len(tasks)) + "）")

    extra = sorted(set(sections) - task_ids)
    if extra:
        lines.append(f"- 注意：draft_answers.md 存在未匹配任务的章节：{', '.join(extra)}")
    lines.extend(["", "## 逐题清单", ""])

    for task in tasks:
        task_id = str(task.get("id"))
        section = sections.get(task_id)
        issues = structure_issues(task, section)
        if not issues:
            structural_pass += 1
        title = ""
        if section and section.get("title"):
            title = str(section["title"])
        heading = f"{task_id} — {title}" if title else task_id
        lines.append(f"- [ ] **{heading}**")
        lines.append(f"  - 题面摘要：{_shorten(task.get('prompt', ''), 140)}")
        if issues:
            lines.append(f"  - 结构预检：❌ {'; '.join(issues)}")
        else:
            lines.append("  - 结构预检：✅ 草案答案 / 来源 URL / 证据摘录 / 人工核验步骤齐全")
        if section:
            lines.append(f"  - 草案答案：{_shorten(section.get('answer', ''), 220)}")
        urls = list(section.get("source_urls", [])) if section else []
        if not urls:
            lines.append("  - 来源 URL 可达性：❌ 无来源 URL")
        else:
            lines.append("  - 来源 URL 可达性：")
            for url in urls:
                default_result = {
                    "skipped": offline,
                    "ok": None,
                    "status": None,
                    "final_url": url,
                    "error": "",
                    "error_type": "",
                    "detail": {
                        "http_status": None,
                        "final_url": url,
                        "error_type": "",
                        "error": "",
                    },
                }
                result = url_results.get(url, default_result)
                detail = result.get("detail") if isinstance(result.get("detail"), dict) else {}
                status = detail.get("http_status", result.get("status"))
                final_url = str(detail.get("final_url") or result.get("final_url") or url)
                error_type = str(detail.get("error_type") or result.get("error_type") or "")
                if offline or result.get("skipped"):
                    lines.append(f"    - ⏭️ 未检查（`--offline`）：{url}")
                    continue
                if result.get("ok"):
                    suffix = f"（重定向 → {final_url}）" if final_url != url else ""
                    lines.append(
                        f"    - ✅ HTTP {status}：{url}{suffix}"
                        f"（detail: HTTP {status} / final_url={final_url} / error_type={error_type or '-'}）"
                    )
                else:
                    error = str(result.get("error") or (f"HTTP {status}" if status else "unreachable"))
                    lines.append(
                        f"    - ⚠️ 待主人人工打开确认/替换来源：{error}：{url}"
                        f"（detail: HTTP {status if status is not None else 'n/a'} / final_url={final_url}"
                        f" / error_type={error_type or '-'}）"
                    )
        if section and section.get("evidence") and section.get("steps"):
            lines.append("  - 人工确认：⬜ 待主人核对证据摘录、人工核验步骤与草案答案后勾选本项")
        else:
            lines.append("  - 人工确认：⬜ 待主人补齐并核对来源、证据与答案后勾选本项")
        lines.append("")

    lines.extend(
        [
            "## 冻结前检查",
            "",
            "- [ ] 20 道题均已逐题打开来源 URL 并核对证据摘录与草案答案。",
            "- [ ] 时效性数值已按冻结日期复核；若官方页面已更新，先修改草案与快照日期。",
            "- [ ] 主人明确同意后再把草案答案整理为冻结 `answers.jsonl`、更新 `manifest.json`（`frozen: true` 与 SHA-256）并标为 v1。",
            "- [ ] 本脚本没有修改答案、没有修改 manifest、没有冻结 v1、没有运行模型。",
            "",
            f"结构预检通过：{structural_pass}/{len(tasks)}",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-dir", type=Path, default=DEFAULT_LIVE_DIR, help="live_web directory")
    parser.add_argument("--output", type=Path, default=None, help="checklist output path")
    parser.add_argument("--offline", action="store_true", help="skip URL reachability checks")
    parser.add_argument("--timeout", type=float, default=10.0, help="per-URL HTTP timeout in seconds")
    parser.add_argument("--workers", type=int, default=6, help="concurrent URL checks")
    args = parser.parse_args(argv)

    live_dir = args.live_dir.resolve()
    tasks_path = live_dir / "tasks.jsonl"
    draft_path = live_dir / "draft_answers.md"
    output_path = (args.output or (live_dir / "VERIFY_CHECKLIST.md")).resolve()
    protected = {tasks_path, draft_path, live_dir / "manifest.json"}
    if output_path in protected:
        parser.error("refusing to overwrite tasks.jsonl, draft_answers.md, or manifest.json")
    if not tasks_path.exists():
        parser.error(f"missing tasks file: {tasks_path}")
    if not draft_path.exists():
        parser.error(f"missing draft answers file: {draft_path}")

    tasks = load_tasks(tasks_path)
    sections = parse_draft_answers(draft_path.read_text(encoding="utf-8"))
    all_urls: List[str] = []
    for task in tasks:
        section = sections.get(str(task.get("id")))
        if section:
            all_urls.extend(section.get("source_urls", []))
    all_urls = list(dict.fromkeys(all_urls))

    if args.offline:
        url_results = {
            url: _url_result(
                ok=None,
                status=None,
                final_url=url,
                error="",
                error_type="",
                skipped=True,
            )
            for url in all_urls
        }
    else:
        url_results = check_urls(all_urls, timeout=args.timeout, workers=args.workers)

    checklist = render_checklist(tasks, sections, url_results, offline=args.offline)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(checklist, encoding="utf-8")

    failed_structure = [
        str(task.get("id"))
        for task in tasks
        if structure_issues(task, sections.get(str(task.get("id"))))
    ]
    print(f"[verify_live_web] tasks={len(tasks)} urls={len(all_urls)} offline={args.offline}")
    print(f"[verify_live_web] structure_failed={len(failed_structure)} output={output_path}")
    if failed_structure:
        print(f"[verify_live_web] failed tasks: {', '.join(failed_structure)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())