"""六包待办项一致性检查：readiness 的 blocked 项 ↔ docs/10 的待 A/F 表。

为什么需要（round38）：两处各自维护条目名，实测有 3 项措辞不同——

    和牌解释（多解释与优先级）  vs  和牌解释完备性与优先级
    役/符/番/点数计算           vs  役/符/番/点数
    出局、遗言与身份披露时点     vs  出局、遗言与披露时点

A 按 docs/10 的名称填完后，readiness 仍会认为这些条目 blocked，因为对不上。
这类"两个清单各写一份"的问题不会自己暴露，必须用检查钉住。

用法：
    .venv/Scripts/python.exe -B tools/check_package_decisions.py
退出码 0 表示两边条目与负责人完全对应。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
READINESS = ROOT / "reports" / "deepseek" / "TASK-15" / "package-readiness.json"
DECISIONS = ROOT / "docs" / "10-decisions.md"

ROW = re.compile(r"^\|\s*(17[A-F])\s*\|\s*([^|]+?)\s*\|\s*([ABDEF])\s*\|")


def normalise(text: str) -> str:
    """去掉括号内容与空白，只留主干，便于跨文档比对。"""
    stripped = re.sub(r"[（(][^）)]*[）)]", "", text)
    return re.sub(r"\s+", "", stripped)


def documented_rows() -> dict[str, dict[str, tuple[str, str]]]:
    """docs/10 的待 A/F 表：包号 → {规范化名: (原名, 负责人)}。"""
    table: dict[str, dict[str, tuple[str, str]]] = {}
    for line in DECISIONS.read_text(encoding="utf-8").splitlines():
        match = ROW.match(line.strip())
        if not match:
            continue
        package, need, owner = match.group(1), match.group(2).strip(), match.group(3)
        table.setdefault(package, {})[normalise(need)] = (need, owner)
    return table


def main() -> int:
    readiness = json.loads(READINESS.read_text(encoding="utf-8"))
    table = documented_rows()

    problems: list[str] = []
    checked = 0
    for package in readiness["packages"]:
        short = package["packageId"].replace("TASK-", "")
        known = table.get(short, {})
        if not known:
            problems.append(f"{short}: docs/10 里没有该包的待办条目")
            continue
        for item in package["blocked"]:
            checked += 1
            key = normalise(item["need"])
            if key not in known:
                problems.append(
                    f"{short}: readiness 的「{item['need']}」在 docs/10 找不到对应行"
                    f"（该包已有：{'、'.join(sorted(known))}）")
                continue
            _, doc_owner = known[key]
            if doc_owner != item["owner"]:
                problems.append(
                    f"{short}: 「{item['need']}」负责人不一致 "
                    f"readiness={item['owner']} docs/10={doc_owner}")

    # 反向：docs/10 有行但 readiness 里已不在 blocked（可能已解决却没更新）
    blocked_keys = {
        (package["packageId"].replace("TASK-", ""), normalise(item["need"]))
        for package in readiness["packages"] for item in package["blocked"]
    }
    for short, items in table.items():
        for key, (need, _owner) in items.items():
            if (short, key) not in blocked_keys:
                problems.append(
                    f"{short}: docs/10 列出「{need}」但 readiness 未标 blocked"
                    f"（可能已解决，需同步两处）")

    if problems:
        for line in problems:
            print(f"[FAIL] {line}")
        print(f"\npackage decisions: {len(problems)} problem(s), {checked} blocked item(s) checked")
        return 1
    print(f"package decisions: {checked} blocked item(s) 与 docs/10 完全对应")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
