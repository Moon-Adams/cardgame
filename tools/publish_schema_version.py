"""发布新机器契约版本：复制源版本的 schema 到新版本目录并重写 $id 与版本号。

0.1.0 冻结保持原字节；语义修正发布新版本（如 0.1.1）。本脚本只做复制与 $id/版本
改写，具体字段修正由 B 在新版本目录内完成后再冻结。
用法：python -B tools/publish_schema_version.py 0.1.0 0.1.1
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "packages" / "contracts" / "schema" / "rules-v1"


def _add_version_to_enums(node, dst: str) -> None:
    """递归把 schemaVersion 的 enum 加入新版本（若 enum 存在）。"""
    if isinstance(node, dict):
        if "schemaVersion" in node and isinstance(node["schemaVersion"], dict):
            enum = node["schemaVersion"].get("enum")
            if isinstance(enum, list) and dst not in enum:
                enum.append(dst)
        for v in node.values():
            _add_version_to_enums(v, dst)
    elif isinstance(node, list):
        for v in node:
            _add_version_to_enums(v, dst)


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: publish_schema_version.py <src> <dst>", file=sys.stderr)
        return 2
    src, dst = sys.argv[1], sys.argv[2]
    src_dir = BASE / src
    dst_dir = BASE / dst
    if not src_dir.is_dir():
        print(f"FAIL: source version {src} not found", file=sys.stderr)
        return 1
    if dst_dir.exists():
        print(f"FAIL: destination {dst} already exists", file=sys.stderr)
        return 1
    dst_dir.mkdir(parents=True)
    for path in sorted(src_dir.iterdir()):
        if path.suffix != ".json":
            continue
        if path.name == "version.json":
            doc = json.loads(path.read_text("utf-8"))
            doc["schemaVersion"] = dst
            doc["semanticVersion"] = dst
            doc["machineVersion"] = dst
            doc["status"] = "draft"
            doc["frozen"] = False
            (dst_dir / path.name).write_text(
                json.dumps(doc, ensure_ascii=False, indent=2) + "\n", "utf-8")
            continue
        # schema/目录数据：递归替换 $id 与所有 $ref 里的版本路径，并同步 schemaVersion enum
        text = path.read_text("utf-8")
        text = text.replace(f"/rules-v1/{src}/", f"/rules-v1/{dst}/")
        doc = json.loads(text)
        if "$id" in doc:
            doc["$id"] = doc["$id"].replace(f"/rules-v1/{src}/", f"/rules-v1/{dst}/")
        _add_version_to_enums(doc, dst)
        (dst_dir / path.name).write_text(
            json.dumps(doc, ensure_ascii=False, indent=2) + "\n", "utf-8")
    print(f"published {dst}/ from {src}/ (schemaVersion={dst})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
