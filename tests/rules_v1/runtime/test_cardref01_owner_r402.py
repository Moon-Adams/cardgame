"""QA-EC89-CARDREF01 · 原例第 3 条：**材料归属**。

PLAN 原文：

> 「**关闭原号剩余的归属／引用义务。** 对照 [C225] 与 [C226]。
> `cardForm.ts` 的 `applyCardAttributes`、`applyCardInstances` 与
> `collectCardReferences` 核**材料模板归属**、**跨来源 ID 重名**、
> **被摆放或读牌节点使用的实例／字段**。引用仍在则指出使用位置并保留工程；
> 无引用可删。**已有对应的独验或直接用例逐项指回即可，只补缺少的证据。**」

## 已有覆盖（逐项指回，不重复写）

`packages/editor/tests/cardForm.test.ts` 里已经覆盖了下面这些，直接指回：

| 义务 | 现有用例 |
| --- | --- |
| 跨来源 ID 重名 | 「比点：**查询 id 重名**要拒」「R223 ③：**重名实例**不能被任选一个读」 |
| 悬空引用 | 「比点：**悬空实例**要拒并保原文」「摆放：**悬空引用**要拒并保原文」 |
| 模板不能当牌摆 | 「单牌摆放：**卡模板**要拒（不能把 `playingCard` 当牌摆）」 |
| 引用仍在 ⇒ 不可删 | 「R223 ①：不能删除**仍被实例覆盖值引用**的属性」<br>「R223 ①：不能删除**仍被判定图读取**的属性」<br>「R224：**单独的摆放引用**也能拦住删除实例」 |
| 无引用 ⇒ 可删 | 「R223 ①：没有任何引用时可以正常删除属性」「R223 ②：没有引用时可以正常移除实例」 |
| 引用扫描认得 readFrom/readField | 「R223：`collectCardReferences` 能抓到 readFrom/readField」 |
| 只认真实引用位置 | 「R224：**普通元数据里的同名字段不拦删除**」「R224：**非 read 节点**带 readFrom 不算读取引用」 |

## 缺的那条（本文件补）

**「`cardAttributes` 只归 `material`」** —— 即：一个定义**不是** `material`，
却自己带 `body.cardAttributes` 时，编译器要**具名拒绝**（否则它会既不算牌模板、
又带着牌字段，读的时候按哪一套都说不清）。

C225 第 1 条原话：「实例与定义不能同名；**`cardAttributes` 只归 `material`**」。

现有 `compile.py` 有一条近似的拒绝 ——
「卡牌实例 `X` 引用的定义 `Y` 不是 material」（实例**引用**非 material）。
但那是"实例指向错误定义"，不是"定义自己越界带 `cardAttributes`"。两者不同：

- 前者：`cards[].definitionId` 指向一个 `region`；
- 后者：一个 `region` 定义自己写了 `cardAttributes`（没被任何实例引用也一样错）。
"""
from __future__ import annotations

import copy
import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from rules_v1.compiler import compile_package  # noqa: E402
from compile_run_driver import build_package  # noqa: E402
from region_event_session import _method_catalog  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
SAVED = ROOT / "reports/codex/TASK-00-15/20261128-round236/exported.json"


def _document() -> dict:
    return json.loads(SAVED.read_text(encoding="utf-8"))


def _compile(document: dict):
    package = build_package(document)
    return compile_package(package, _method_catalog(package.schemaVersion), {})


def _messages(diagnostics) -> list[str]:
    return [str(getattr(one, "message", one)) for one in diagnostics]


class TestCardAttributesBelongToMaterial(unittest.TestCase):
    """`cardAttributes` 只归 `material`（C225 第 1 条）。"""

    def setUp(self):
        if not SAVED.exists():
            raise unittest.SkipTest("缺原例工程")

    def test_original_project_compiles(self):
        """先确认原例本身能编译 —— 否则下面的拒绝说明不了任何事。"""
        _compiled, diagnostics = _compile(_document())
        self.assertEqual(_messages(diagnostics), [], "原例应当无诊断")

    def test_definition_that_is_not_material_cannot_carry_card_attributes(self):
        """把 `cardAttributes` 挂到一个**非 material** 的定义上，必须具名拒绝。

        这条就是"归属"本身：牌字段不是谁都能声明的。
        """
        document = _document()
        definitions = document.get("definitions") or []
        # 找一条**不是** material 的定义（原例里有 region）
        target = next((one for one in definitions
                       if one.get("kind") != "material"), None)
        self.assertIsNotNone(target, "原例里没有非 material 定义，改用别的样本")
        for one in definitions:
            if one is target:
                body = copy.deepcopy(one.get("body") or {})
                body["cardAttributes"] = {
                    "rank": {"type": "integer", "default": 1},
                }
                one["body"] = body
        _compiled, diagnostics = _compile(document)
        messages = _messages(diagnostics)
        self.assertTrue(messages,
                        "非 material 定义带 cardAttributes 应当被拒绝，实际通过了")
        joined = " ".join(messages)
        self.assertTrue("cardAttributes" in joined or "material" in joined,
                        f"拒绝要说清是 cardAttributes / material 的问题：{joined}")

    def test_renaming_instance_to_definition_id_is_rejected(self):
        """**实例与定义不能同名**（C225 第 1 条同句）。

        原例里 `left` 是实例、`playingCard` 是定义。把实例改成用定义的名字，
        必须被拒绝 —— 否则"读 `left`"到底是模板还是那张牌就分不清。
        """
        document = _document()
        cards = (document.get("initialSetup") or {}).get("cards") or []
        definition_id = ""
        for one in definitions_of(document):
            if one.get("kind") == "material":
                definition_id = str(one.get("id") or "")
                break
        self.assertNotEqual(definition_id, "", "原例里没有 material 定义")
        for one in cards:
            one["id"] = definition_id
        _compiled, diagnostics = _compile(document)
        messages = _messages(diagnostics)
        self.assertTrue(messages,
                        "实例与定义同名应当被拒绝，实际通过了")
        joined = " ".join(messages)
        self.assertTrue("同名" in joined or "重名" in joined
                        or definition_id in joined,
                        f"拒绝要说清重名：{joined}")


def definitions_of(document: dict) -> list[dict]:
    return list(document.get("definitions") or [])


if __name__ == "__main__":
    unittest.main()
