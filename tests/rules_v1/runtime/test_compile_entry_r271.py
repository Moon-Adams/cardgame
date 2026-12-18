"""R271-1/R271-2：从**作者包**经 `build_package` → `compile_package` → 调用。

C 明确指出：我此前的自测"从手工 CompiledPackage 起步，跳过了会报错的编译入口"，
所以看不到真实问题。这份测试**不手搭产物**，一律走真实编译。

用**实际**的 0.2.9 方法目录（`packages/contracts/schema/rules-v1/0.2.9/`），
不是手写 dict —— 手写 dict 会再次把我的假设当成事实。
"""
from __future__ import annotations

import json
import pathlib
import unittest

from rules_v1.compiler.compile import compile_package
from rules_v1.model.representations import AuthorPackage

CATALOG_PATH = (pathlib.Path("packages/contracts/schema/rules-v1/0.2.9")
                / "method-catalog.json")


def _catalog() -> dict:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def _package(*, field_extra: dict | None = None,
             invocations: list | None = None,
             with_resets: bool = False) -> AuthorPackage:
    """一个最小的合法 0.2.9 作者包：一张牌、一个字段、一条事件。"""
    rank = {"type": "integer", "default": 3, "integerMin": 0, "integerMax": 10,
            "unit": "point",
            "writes": {"T.FORM": ["set"],
                       "H.WRITE": ["set", "add", "subtract", "reset"]}}
    if with_resets:
        # 编译器要求：`resets` 的键**必须**是执行 reset 的调用 id。
        rank["resets"] = {"turnReset": 7}
    if field_extra:
        rank.update(field_extra)
    doc = {
        "schemaVersion": "0.2.9", "semanticVersion": "0.2.9",
        "packageId": "r271", "revision": 1,
        "definitions": [
            {"kind": "material", "id": "playingCard", "body": {
                "materialKind": "card",
                "appearance": {"version": "1.0.0", "forms": [
                    {"formId": "plain",
                     "faces": [{"faceId": "front", "style": {}}]},
                ]},
                "cardAttributes": {"rank": rank},
                "cardForms": {"initial": "plain", "transitions": []},
            }},
            {"kind": "region", "id": "board", "fields": ["members"]},
        ],
        "initialSetup": {
            "cards": [{"id": "left", "definitionId": "playingCard"},
                      {"id": "right", "definitionId": "playingCard"}],
            "players": [], "regions": [],
        },
        "flows": [{"id": "main", "states": ["s1", "s2"]}],
        "queries": [],
        "events": [{"id": "turnCard", "flowId": "main", "priority": 1,
                    "binding": {"state": "s1"},
                    "control": {"transition": "s2"},
                    "segments": {"paymentInvocationIds": [],
                                 "resultInvocationIds":
                                     [i["id"] for i in (invocations or [])]}}],
        "invocations": invocations or [],
    }
    return AuthorPackage(
        schemaVersion=doc["schemaVersion"],
        semanticVersion=doc["semanticVersion"],
        packageId=doc["packageId"],
        revision=doc["revision"],
        definitions=tuple(doc["definitions"]),
        flows=tuple(doc["flows"]),
        events=tuple(doc["events"]),
        invocations=tuple(doc["invocations"]),
        queries=tuple(doc["queries"]),
        initialSetup=doc["initialSetup"],
    )


def _card_write(field_path="rank", operation="set", value=None,
                instance="left", invocation_id="turnLeft") -> dict:
    params = {"fieldPath": field_path, "operation": operation}
    if value is not None:
        params["value"] = value
    return {"id": invocation_id,
            "receiverBinding": {"instanceId": instance, "kind": "material"},
            "methodBinding": {"methodId": "H.WRITE"},
            "parameters": params,
            "flowId": "main", "eventId": "turnCard"}


def _codes(diags) -> list[str]:
    return [d.code for d in diags if d.severity in ("error", "fatal")]


class TestRealCatalogIsUsed(unittest.TestCase):
    def test_catalog_file_exists_and_is_029(self):
        self.assertTrue(CATALOG_PATH.exists(), str(CATALOG_PATH))
        catalog = _catalog()
        self.assertEqual(str(catalog.get("version")), "0.2.9")
        tform = next(m for m in catalog["methods"] if m["methodId"] == "T.FORM")
        # 0.2.9 的 T.FORM 只有 form；旧版还有 updates
        self.assertEqual([p["name"] for p in tform["parameters"]], ["form"])


class TestCompileEntryAcceptsCardWrite(unittest.TestCase):
    def test_set_zero_compiles(self):
        compiled, diags = compile_package(
            _package(invocations=[_card_write(operation="set", value=0)]),
            _catalog(), {})
        self.assertEqual(_codes(diags), [],
                         [f"{d.code}: {d.message}" for d in diags])
        self.assertIsNotNone(compiled)

    def test_reset_without_value_compiles(self):
        """`reset` 省略 `value` —— 带上反而该被拒。"""
        compiled, diags = compile_package(
            _package(invocations=[_card_write(operation="reset",
                                              invocation_id="turnReset")],
                     with_resets=True),
            _catalog(), {})
        self.assertEqual(_codes(diags), [],
                         [f"{d.code}: {d.message}" for d in diags])

    def test_reset_with_value_is_rejected(self):
        """"reset 省略 value" 是**必填的省略**，不能带着。"""
        _, diags = compile_package(
            _package(invocations=[_card_write(operation="reset", value=1,
                                              invocation_id="turnReset")],
                     with_resets=True),
            _catalog(), {})
        self.assertIn("COMPILE-002", _codes(diags),
                      [f"{d.code}: {d.message}" for d in diags])


class TestCapabilityByReceiver(unittest.TestCase):
    def test_card_instance_receiver_is_allowed(self):
        compiled, diags = compile_package(
            _package(invocations=[_card_write(operation="set", value=0)]),
            _catalog(), {})
        self.assertNotIn("COMPILE-003", _codes(diags),
                         [d.message for d in diags])

    def test_region_receiver_is_rejected(self):
        """**R271-1**：`H.WRITE` 目前只接卡牌实例；区域宿主必须拒绝。"""
        invocation = _card_write(operation="set", value=0)
        invocation["receiverBinding"] = {"instanceId": "board",
                                         "kind": "region"}
        _, diags = compile_package(_package(invocations=[invocation]),
                                   _catalog(), {})
        self.assertIn("COMPILE-003", _codes(diags),
                      [d.message for d in diags])
        message = next(d.message for d in diags if d.code == "COMPILE-003")
        self.assertIn("宿主", message)

    def test_unauthorized_operation_is_rejected_at_runtime(self):
        """未授权的操作在编译期通过（授权是运行期判定），运行期拒绝。"""
        from rules_v1.runtime.region_method_plan import plan_card_write
        from rules_v1.domain.errors import BusinessFailure

        declaration = {"type": "integer", "integerMin": 0, "integerMax": 10,
                       "writes": {"H.WRITE": ["set"]}}
        from rules_v1.model.instance import MatchState
        state = MatchState(match_id="m", package_ref="p", semantic_version="0.2.9",
                          cardValues={"left": {"rank": 3}})
        with self.assertRaises(BusinessFailure):
            plan_card_write(state, "left",
                            {"fieldPath": "rank", "operation": "add", "value": 1},
                            declaration)


class TestFinalValueValidation(unittest.TestCase):
    """R271-2：终值按**真实声明**核；按返回的诊断拒绝。"""

    def _decl(self, **extra) -> dict:
        base = {"type": "enum", "enumValues": ["fire", "water"],
                "writes": {"H.WRITE": ["set"]}}
        base.update(extra)
        return base

    def _plan(self, declaration, value):
        from rules_v1.domain.errors import BusinessFailure
        from rules_v1.model.instance import MatchState
        from rules_v1.runtime.region_method_plan import plan_card_write

        state = MatchState(match_id="m", package_ref="p",
                          semantic_version="0.2.9",
                          cardValues={"left": {"elem": "water"}})
        try:
            plan_card_write(state, "left",
                            {"fieldPath": "elem", "operation": "set",
                             "value": value}, declaration)
        except BusinessFailure as failure:
            return str(failure)
        return None

    def test_legal_enum_value_is_kept(self):
        self.assertIsNone(self._plan(self._decl(), "fire"))

    def test_unknown_enum_member_is_rejected(self):
        """只允许 fire/water 的字段，写 ghost 必须拒绝。"""
        problem = self._plan(self._decl(), "ghost")
        self.assertIsNotNone(problem, "ghost 本应被拒")
        self.assertIn("ghost", problem)

    def test_non_nullable_enum_rejects_null(self):
        problem = self._plan(self._decl(), None)
        self.assertIsNotNone(problem, "非 nullable 枚举不该接受 null")
        self.assertIn("null", problem)

    def test_nullable_enum_accepts_null(self):
        self.assertIsNone(self._plan(self._decl(nullable=True), None))


if __name__ == "__main__":
    unittest.main()
