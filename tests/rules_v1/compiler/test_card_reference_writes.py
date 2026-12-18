"""C504：编译必须保留作者声明的引用写授权（`writes`）。

缺陷（C504 报障 `QA-M005-WRITEPROJECTION01`）：

`_check_cards` 为 `ref` 与引用集合建立字段元数据时**漏了 `writes`**。
第一轮在 ref / bounded_set 分支就把 `fields[field_name] = meta` 之后
`continue` 走了；第二轮（校验 `writes` 的那一遍）只校验、不落盘，
不像处理 `resets` 那样保存。于是：

- 装配阶段（物料包）`{'H.WRITE': ['set']}` 在编成产物里变成 `{}`；
- `plan_card_write` 按**实际编译声明**查授权，如实拒绝「未授权」。

这些用例直接看**编译产物**里的 `cardIndex` 声明，
不经过运行时，避免把授权丢失与运行时行为混在一起判断。
"""
from __future__ import annotations

import unittest

from rules_v1.compiler.compile import compile_package
from rules_v1.model.representations import AuthorPackage, Definition

WRITE = {"H.WRITE": ["set"]}


def _catalog() -> dict:
    return {"schemaVersion": "0.2.9", "version": "0.2.9",
            "methods": [{"methodId": "H.WRITE", "operations": ["set"],
                         "targetKinds": ["material"]}],
            "queryConfigs": [], "composeConfigs": []}


def _package(*, single: dict, collection: dict) -> AuthorPackage:
    """一张卡，带一个单值引用与一个引用集合；`writes` 由调用方给。"""
    return AuthorPackage(
        schemaVersion="0.2.9", semanticVersion="0.2.9",
        packageId="c504", revision=1,
        definitions=[
            Definition("material", "card_t", body={
                "materialKind": "card",
                "appearance": {"version": "1.0.0", "forms": [
                    {"formId": "plain",
                     "faces": [{"faceId": "f", "style": {"text": "p"}}]},
                ]},
                "cardAttributes": {
                    "home": {
                        "type": "ref", "refKind": "location",
                        "nullable": True, "source": "instance",
                        "default": None, **single},
                    "berth": {
                        "type": "bounded_set", "itemType": "ref",
                        "refKind": "location", "source": "instance",
                        "maxCount": 3, "minCount": 0, "default": [], **collection},
                },
            }),
        ],
        flows=[{"id": "main", "states": ["s1"]}],
        events=[], invocations=[], queries=[],
        initialSetup={"cards": [{"id": "left", "definitionId": "card_t"}],
                      "players": [], "regions": []},
    )


def _compiled_fields(package: AuthorPackage) -> dict:
    """编译产物里这张卡的字段元数据。

    注意：`cardIndex.definitions[<定义 id>]` **本身就是字段表**
    （没有 `cardAttributes` 这一层再包一次）。
    """
    compiled, diags = compile_package(package, _catalog(), {})
    if diags:
        raise AssertionError(f"不该有诊断：{[d.message for d in diags]}")
    cards = (compiled.cardIndex or {}).get("definitions") or {}
    fields = cards.get("card_t")
    if not isinstance(fields, dict):
        raise AssertionError(f"编译产物里没有 card_t 的字段表：{sorted(cards)}")
    return fields


class CompileKeepsReferenceWritesTests(unittest.TestCase):
    """C504：引用字段的 `writes` 要留在编译产物里。"""

    def test_single_reference_keeps_writes(self) -> None:
        """实例来源的单值引用（允许为空、初值 null）要保留 `writes`。"""
        fields = _compiled_fields(_package(single={"writes": WRITE},
                                           collection={}))
        self.assertEqual(fields["home"].get("writes"), WRITE,
                         "单值 ref 的 H.WRITE 授权不能在编译时丢掉")
        self.assertIsNone(fields["home"].get("default"),
                          "初值 null 要照原样保留")
        self.assertTrue(fields["home"].get("nullable"),
                        "允许为空要照原样保留")

    def test_reference_collection_keeps_writes(self) -> None:
        """`bounded_set` + `itemType=ref` 同样要保留 `writes`。"""
        fields = _compiled_fields(_package(single={},
                                           collection={"writes": WRITE}))
        self.assertEqual(fields["berth"].get("writes"), WRITE,
                         "引用集合的 H.WRITE 授权不能在编译时丢掉")
        self.assertEqual(fields["berth"].get("maxCount"), 3)
        self.assertEqual(fields["berth"].get("minCount"), 0,
                         "合法的 0 下限要保留")

    def test_both_fields_authorized_together(self) -> None:
        """两个字段同时授权：各自都拿到自己的那份声明。"""
        fields = _compiled_fields(_package(single={"writes": WRITE},
                                           collection={"writes": WRITE}))
        self.assertEqual(fields["home"].get("writes"), WRITE)
        self.assertEqual(fields["berth"].get("writes"), WRITE)

    def test_revoked_reference_has_no_writes(self) -> None:
        """撤销授权（不写 `writes`）：产物里**不得**凭空补出授权。"""
        fields = _compiled_fields(_package(single={}, collection={}))
        self.assertNotIn("writes", fields["home"],
                         "没声明就不能有授权，编译不得自行补权")
        self.assertNotIn("writes", fields["berth"],
                         "没声明就不能有授权，编译不得自行补权")

    def test_only_declared_field_gets_writes(self) -> None:
        """只给单值授权时，集合那份不能被顺带补上。"""
        fields = _compiled_fields(_package(single={"writes": WRITE},
                                           collection={}))
        self.assertEqual(fields["home"].get("writes"), WRITE)
        self.assertNotIn("writes", fields["berth"],
                         "授权要逐字段保留，不能外溢到同卡其他字段")

    def test_non_reference_types_keep_c504_behaviour(self) -> None:
        """C505：混合类型对照 —— 只有**引用类**字段恢复授权。

        C504 的报障范围仅限引用。v1 的修法无条件落盘，把 bool / enum /
        整数集合也从未投影变成了投影 `H.WRITE`，等于扩大了 C504 的范围。
        这里按 `scope.log` 的口径锁定：

        - `home`(ref) / `berth`(bounded_set+itemType=ref) → 投影出 `writes`；
        - `flag`(bool) / `kind`(enum) / `group`(bounded_set+itemType=integer)
          → 与 C504 一致，**不投影** `writes`；
        - `n`(integer) → 与 C504 一致，**本来就有** `writes`，必须保持。
        """
        controls = {
            "flag": {"type": "bool", "default": True},
            "n": {"type": "integer", "default": 1,
                  "integerMin": 0, "integerMax": 3},
            "group": {"type": "bounded_set", "itemType": "integer",
                      "minCount": 0, "maxCount": 3, "default": []},
            "kind": {"type": "enum", "enumValues": ["a", "b"],
                     "default": "a"},
        }
        for name, spec in controls.items():
            with self.subTest(field=name):
                package = _package(single={"writes": WRITE},
                                   collection={"writes": WRITE})
                body = package.definitions[0].body["cardAttributes"]
                body[name] = dict(source="instance", writes=WRITE, **spec)
                fields = _compiled_fields(package)

                # 引用类照旧拿到授权
                self.assertEqual(fields["home"].get("writes"), WRITE)
                self.assertEqual(fields["berth"].get("writes"), WRITE)
                # 非引用字段按类型保持 C504 的行为
                if name == "n":
                    self.assertEqual(
                        fields[name].get("writes"), WRITE,
                        "整数原本就投影 writes，不能因本次收窄而丢")
                else:
                    self.assertNotIn(
                        "writes", fields[name],
                        f"{name}（{spec['type']}）在 C504 里不投影 writes，"
                        f"收窄后也不该有")


if __name__ == "__main__":
    unittest.main()
