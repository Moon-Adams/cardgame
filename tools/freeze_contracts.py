"""契约目录 frozen-files.json 的生成与核验。

冻结 0.1.0 后目录文件保持原字节：version.json 的 frozen=true 时本工具只核验
（对比现有 frozen-files.json 与当前文件摘要，不一致则退出非零），不再重签；
frozen=false 时才生成/更新清单。语义变化发布新版本目录。
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from rules_v1._meta import MACHINE_VERSION  # noqa: E402

SCHEMA_DIR = ROOT / "packages" / "contracts" / "schema" / "rules-v1" / MACHINE_VERSION


def _compute() -> dict[str, str]:
    files: dict[str, str] = {}
    for path in sorted(SCHEMA_DIR.iterdir()):
        if path.suffix == ".json" and path.name != "frozen-files.json":
            files[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return files


def main() -> int:
    version = json.loads((SCHEMA_DIR / "version.json").read_text("utf-8"))
    current = _compute()
    if version.get("frozen"):
        frozen_path = SCHEMA_DIR / "frozen-files.json"
        if not frozen_path.is_file():
            print("FAIL: frozen=true 但缺少 frozen-files.json", file=sys.stderr)
            return 1
        frozen = json.loads(frozen_path.read_text("utf-8")).get("files", {})
        mismatches = {k for k in set(current) | set(frozen)
                      if current.get(k) != frozen.get(k)}
        if mismatches:
            print(f"FAIL: 冻结文件已改变，拒绝重签: {sorted(mismatches)}", file=sys.stderr)
            return 1
        print(f"OK: 冻结清单核验通过，{len(current)} 文件摘要一致")
        return 0
    (SCHEMA_DIR / "frozen-files.json").write_text(
        json.dumps({"version": "0.1.0", "files": current},
                   ensure_ascii=False, indent=2) + "\n", "utf-8")
    print(f"frozen-files.json updated: {len(current)} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
