"""Fetch or verify release-distributed assets that are not tracked in git.

Usage:
    python scripts/fetch_assets.py --check
    HB_ASSET_BASE_URL=https://<release-asset-host>/<tag> python scripts/fetch_assets.py --fetch
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Dict, List

ASSETS: List[Dict[str, object]] = [
    {
        "path": "skills/attachment_clues/rec.onnx",
        "release_name": "rec.onnx",
        "size": 10857958,
        "sha256": "48fc40f24f6d2a207a2b1091d3437eb3cc3eb6b676dc3ef9c37384005483683b",
        "description": "PP-OCR recognition model",
    },
    {
        "path": "dsh_agent.exe",
        "release_name": "dsh_agent.exe",
        "size": 6144,
        "sha256": "d9a2838fc6110d5c98a3af29c19c501f2782d88ae3cc2e94033420ef33da0bc1",
        "description": "C# launcher compiled from tools/launcher.cs",
    },
    {
        "path": "tools/crypto_cli.exe",
        "release_name": "crypto_cli.exe",
        "size": 318464,
        "sha256": "14f861b49039a68d7541a922295433555181ba56ad134b8d6d296ff686621531",
        "description": "C++ accelerator compiled from tools/crypto_cli.cpp",
    },
]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_asset(root: Path, asset: Dict[str, object]) -> str:
    path = root / str(asset["path"])
    if not path.is_file():
        return f"MISSING {asset['path']}"
    size = path.stat().st_size
    if size != int(asset["size"]):
        return f"SIZE_MISMATCH {asset['path']} expected={asset['size']} actual={size}"
    digest = sha256_file(path)
    if digest != str(asset["sha256"]):
        return f"SHA256_MISMATCH {asset['path']} expected={asset['sha256']} actual={digest}"
    return f"OK {asset['path']}"


def fetch_assets(base_url: str, root: Path, timeout: float = 30.0) -> int:
    base = base_url.rstrip("/") + "/"
    failures = 0
    for asset in ASSETS:
        target = root / str(asset["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        url = base + str(asset["release_name"])
        tmp_path: Path | None = None
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                with tempfile.NamedTemporaryFile(delete=False, dir=str(target.parent)) as tmp:
                    tmp_path = Path(tmp.name)
                    while True:
                        chunk = resp.read(1024 * 1024)
                        if not chunk:
                            break
                        tmp.write(chunk)
            digest = sha256_file(tmp_path)
            size = tmp_path.stat().st_size
            if size != int(asset["size"]) or digest != str(asset["sha256"]):
                failures += 1
                print(
                    f"REJECTED {asset['path']} size={size} sha256={digest}",
                    file=sys.stderr,
                )
                tmp_path.unlink(missing_ok=True)
                continue
            tmp_path.replace(target)
            print(f"FETCHED {asset['path']}")
        except Exception as exc:
            failures += 1
            print(f"ERROR {asset['path']}: {type(exc).__name__}: {exc}", file=sys.stderr)
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify local assets (default)")
    parser.add_argument("--fetch", action="store_true", help="download missing/invalid assets")
    parser.add_argument(
        "--base-url",
        default=os.environ.get("HB_ASSET_BASE_URL", ""),
        help="base URL hosting release assets (or set HB_ASSET_BASE_URL)",
    )
    parser.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    args = parser.parse_args()
    root = Path(args.root).resolve()
    if args.fetch:
        if not args.base_url:
            print("HB_ASSET_BASE_URL (or --base-url) is required for --fetch", file=sys.stderr)
            return 2
        return fetch_assets(args.base_url, root)
    errors = 0
    for asset in ASSETS:
        result = verify_asset(root, asset)
        print(result)
        if not result.startswith("OK "):
            errors += 1
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())