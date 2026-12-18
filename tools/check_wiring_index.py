"""方法接入状态一致性检查：登记表 ↔ docs/15 缺口节。

为什么需要：docs/15 有一节列出「五个未接入 `Z.*` 的缺口」，而实际未接入清单
来自 `runtime/wiring.py`。两处各写一份就会漂移——接了一个方法却忘了删文档，
或文档删了但代码没接。这类不一致由本检查钉住。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from rules_v1.model.loader import load_method_catalog          # noqa: E402
from rules_v1.runtime.wiring import unwired_methods           # noqa: E402

INDEX = ROOT / "docs" / "15-module-interface-index.md"
SECTION = re.compile(r"### 五个未接入 `Z\.\*` 的缺口")
ROW = re.compile(r"^\|\s*`(Z\.[A-Z_]+)`\s*\|")


def documented_unwired() -> list[str]:
    text = INDEX.read_text(encoding="utf-8")
    start = SECTION.search(text)
    if start is None:
        return []
    found: list[str] = []
    for line in text[start.end():].splitlines():
        if line.startswith("### "):
            break
        match = ROW.match(line.strip())
        if match:
            found.append(match.group(1))
    return found


def main() -> int:
    catalog = [m["methodId"] for m in load_method_catalog().get("methods", [])]
    actual = list(unwired_methods(catalog))
    documented = documented_unwired()

    problems: list[str] = []
    if not documented:
        problems.append("docs/15 里找不到缺口节（标题或表格格式变了）")
    for method in actual:
        if method not in documented:
            problems.append(f"{method} 实际未接入，但 docs/15 缺口节没列")
    for method in documented:
        if method not in actual:
            problems.append(f"{method} 在 docs/15 列为未接入，但登记表已含它")

    if problems:
        for line in problems:
            print(f"[FAIL] {line}")
        print(f"\nwiring index: {len(problems)} problem(s)；"
              f"实际未接入 {len(actual)}，文档列出 {len(documented)}")
        return 1
    print(f"wiring index: 未接入 {len(actual)} 项与 docs/15 缺口节一致"
          f"（{', '.join(actual)}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
