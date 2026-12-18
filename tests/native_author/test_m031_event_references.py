"""C463 `QA-M031-CANDIDATE01-v6`：事件引用按真实结构识别。

C463 独验指出 v5 的两条断言本身是错的：
- 「未知方法按参数名命中」（自造 `members` 猜物料）——C463 要求**移除**这个回退；
- 「方法 ID 同名即命中」（`methodBinding.methodId` 当定义引用）——方法 ID 不是定义。

同时报了两条决定性缺陷，本文件把它们钉成具名用例：
- **事件对象实例断供被放行**：`Z.FACE.member=shieldPawn`，`shieldPawn` 是 `shield` 的实例；
  删掉最后供应的 `shield` 必须拦住。
- **无关同名方法拦住合法换包**：`methodBinding.methodId='Z.FACE'` 与待删定义同名，不该拦。

真实工程形状见 [C463 探针](../../reports/codex/TASK-00-15/20261212-round463/m031-probe.py)。
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import rules_assembly as ra        # noqa: E402


class CatalogNamespaceTests(unittest.TestCase):
    """按真实方法目录区分引用**命名空间**（C462 关闭项，须保留）。"""

    def test_player_reference_is_not_a_material_consumer(self) -> None:
        """`M.INIT.players` 是 `bounded_set<playerRef>` → 同名不是物料定义消费者。"""
        invocation = {"id": "op", "methodBinding": {"methodId": "M.INIT"},
                      "parameters": {"players": ["shield"]}}
        self.assertFalse(ra._invocation_uses(invocation, "shield"))

    def test_material_definition_reference_is_a_consumer(self) -> None:
        """`Z.STOCK.definition` 是 `materialDefRef` → 同名是消费者。"""
        invocation = {"id": "op", "methodBinding": {"methodId": "Z.STOCK"},
                      "parameters": {"definition": "shield", "count": 1}}
        self.assertTrue(ra._invocation_uses(invocation, "shield"))

    def test_region_reference_is_not_a_material_consumer(self) -> None:
        """`Z.STOCK.target` 是 `regionRef` → 同名不是消费者。"""
        invocation = {"id": "op", "methodBinding": {"methodId": "Z.STOCK"},
                      "parameters": {"target": "shield", "count": 1}}
        self.assertFalse(ra._invocation_uses(invocation, "shield"))

    def test_declared_types_come_from_the_real_catalog(self) -> None:
        """类型表来自 0.2.9 真实目录，不是硬编码。"""
        self.assertEqual(ra._declared_param_types("M.INIT").get("players"),
                         "bounded_set<playerRef>")
        self.assertEqual(ra._declared_param_types("Z.STOCK").get("definition"),
                         "materialDefRef")


class UndeclaredParamTests(unittest.TestCase):
    """C463：未声明类型的参数**不猜**（v5 的自造参数名回退已删除）。"""

    def test_undeclared_members_are_not_consumers(self) -> None:
        invocation = {"id": "op", "methodBinding": {"methodId": "Z.FACE"},
                      "parameters": [{"members": ["shield"]}]}
        self.assertFalse(ra._invocation_uses(invocation, "shield"),
                         "未声明的 members 不能猜成物料消费者（C463 明确移除）")

    def test_unknown_method_is_not_a_consumer(self) -> None:
        invocation = {"id": "op", "methodBinding": {"methodId": "X.NOT.A.METHOD"},
                      "parameters": [{"members": ["shield"]}]}
        self.assertFalse(ra._invocation_uses(invocation, "shield"),
                         "目录里查不到的方法不能按参数名命中")


class MethodIdIsNotADefinitionTests(unittest.TestCase):
    """C463：`methodBinding.methodId` 是方法 ID，不是定义引用。"""

    def test_same_name_method_id_is_not_a_consumer(self) -> None:
        invocation = {"id": "op",
                      "methodBinding": {"methodId": "Z.FACE"},
                      "receiverBinding": {"instanceId": "table", "kind": "region"},
                      "parameters": {"member": "pawnA", "facing": "face_down"}}
        self.assertFalse(ra._invocation_uses(invocation, "Z.FACE"),
                         "同名方法 ID 不能被当成物料定义消费者（会误拦合法换包）")


class ReceiverBindingKindTests(unittest.TestCase):
    """C463：`receiverBinding` 按**绑定种类与来源**解析。"""

    def test_region_receiver_is_not_a_definition_reference(self) -> None:
        """`kind=region` 的 `table` 是区域名，不是物料定义。"""
        invocation = {"id": "op",
                      "methodBinding": {"methodId": "Z.FACE"},
                      "receiverBinding": {"instanceId": "table", "kind": "region"},
                      "parameters": {"member": "pawnA", "facing": "face_down"}}
        self.assertFalse(ra._invocation_uses(invocation, "table"))

    def test_material_receiver_resolves_via_instance(self) -> None:
        """`kind=material` 的 `left` 经开局牌实例指向 `black` → 是 `black` 的消费者。"""
        invocation = {"id": "op",
                      "methodBinding": {"methodId": "T.CARD_FLIP"},
                      "receiverBinding": {"instanceId": "left", "kind": "material"},
                      "parameters": {"facing": "face_up"}}
        self.assertTrue(ra._invocation_uses(invocation, "black",
                                            {"left": "black"}, {"left": "black"}))


class InstanceSupplyTests(unittest.TestCase):
    """C463 决定性缺陷：**事件对象实例断供**必须拦住。

    `Z.FACE.member=shieldPawn`，`shieldPawn` 是 `shield` 的实例。
    删掉最后供应的 `shield` 时，这条调用就断供了——v5 把它放行了。
    """

    def test_instance_argument_resolves_to_its_definition(self) -> None:
        invocation = {"id": "op",
                      "methodBinding": {"methodId": "Z.FACE"},
                      "receiverBinding": {"instanceId": "table", "kind": "region"},
                      "parameters": {"member": "shieldPawn",
                                     "facing": "face_down"}}
        mapping = {"shieldPawn": "shield"}
        self.assertTrue(
            ra._invocation_uses(invocation, "shield", mapping, mapping),
            "实例 shieldPawn 属于定义 shield，删除 shield 会打断这条调用")

    def test_unrelated_instance_is_not_a_consumer(self) -> None:
        invocation = {"id": "op",
                      "methodBinding": {"methodId": "Z.FACE"},
                      "receiverBinding": {"instanceId": "table", "kind": "region"},
                      "parameters": {"member": "pawnA", "facing": "face_down"}}
        mapping = {"shieldPawn": "shield", "pawnA": "pawn"}
        self.assertFalse(ra._invocation_uses(invocation, "shield", mapping, mapping),
                         "pawnA 属于 pawn，不是 shield 的消费者")


class InstanceMapTests(unittest.TestCase):
    """`_instance_definitions` 要能从开局实例建出映射。"""

    def test_builds_map_from_initial_setup(self) -> None:
        project = {"document": {"initialSetup": {
            "cards": [{"id": "left", "definitionId": "black"}],
            "materials": [{"id": "shieldPawn", "definitionId": "shield"}],
            "placements": []}}}
        found = ra._instance_definitions(project)
        self.assertEqual(found.get("left"), "black")
        self.assertEqual(found.get("shieldPawn"), "shield")


if __name__ == "__main__":
    unittest.main()
