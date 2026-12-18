"""验证六包 ready 项是否真的能被作者包消费（round104）。

**为什么要做这个：** 六包看板把 14 项标成 ready（`present`），意思是
「规则书有、代码也有」。但「代码里有」不等于「作者包能调用」。
round103 我已承认门禁数量增加不代表六包进展；本轮改为**证伪 ready 的说法**。

检查对象：17C 的「牌型识别」。
- `runtime/doudizhu_turn.py` 提供 `recognize` / `compare` / `play`；
- 但它**不在** `EXECUTABLE_METHODS` 里（9 个可执行方法全是 Z.*）；
- `query/pattern.py` 只是数据结构构造，不是表达式可调用的查询工具。

结论：牌型识别**只能被测试与探针调用**，作者包无法触达。
这不是缺陷，但它让「17C 牌型识别 ready」这句话容易被误读成「已可用于演示」。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from rules_v1.model.loader import load_method_catalog  # noqa: E402
from rules_v1.runtime.wiring import (  # noqa: E402
    EXECUTABLE_METHODS,
    unwired_methods,
)


def main() -> int:
    problems: list[str] = []
    catalog_ids = [item["methodId"] for item in load_method_catalog()["methods"]]

    # ① 牌型识别相关入口都不在可执行方法里
    pattern_entries = {"Z.PATTERN", "Z.RECOGNIZE", "Z.COMPARE", "T.PATTERN"}
    reachable = pattern_entries & set(EXECUTABLE_METHODS)
    if reachable:
        problems.append(
            f"牌型相关方法意外可执行：{sorted(reachable)}——本检查的前提变了，需重写")

    # ② 也不在方法目录里（连声明都没有）
    declared = pattern_entries & set(catalog_ids)
    if declared:
        problems.append(f"牌型相关方法在目录里：{sorted(declared)}")

    # ③ 未接入清单与可执行清单不该包含牌型入口
    unwired = set(unwired_methods(catalog_ids))
    if pattern_entries & unwired:
        problems.append(
            f"牌型入口出现在未接入清单：{sorted(pattern_entries & unwired)}")

    if problems:
        for line in problems:
            print(f"[FAIL] {line}")
        return 1

    print(
        "six-pack consumability: 牌型识别（recognize/compare/play）"
        f"**不在** {len(EXECUTABLE_METHODS)} 个可执行方法内，"
        "也不在方法目录声明内 → 作者包无法调用，"
        "只能由测试/探针直接 import。"
    )
    print("  → 「17C 牌型识别 ready」应读作「领域逻辑已具备」，"
          "**不是**「作者包已可演示斗地主出牌」。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
