"""M005-RESET-MODEL-C503 绑定已发布的卡牌引用重置。

具名：*按 C503 仅验卡实例引用绑定及重开、不匹配调用和不存在目标拒绝。*

范围：`set_reference_reset(package, material_id, field, project,
invocation_id, target_id)`——只接**已有实例来源、`refKind=card` 的单值引用**，
调用归属由已签 `list_reset_candidates` 确认，目标由已签
`reference_candidates(project, "card")` 校验；成功写
`resets[invocationId]` 并给 `H.WRITE` 补 `reset` 授权（已授权不重复）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_material_ref_reset
```
"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md              # noqa: E402
from native_author import material_ref_reset as mrr            # noqa: E402
from native_author import material_refs as mr                  # noqa: E402
from native_author import rules_assembly as ra                 # noqa: E402
from native_author import rules_document as rd                 # noqa: E402

CARD_DEFINITION = "black"
FIELD = "buddy"
RESET_ID = "resetBuddy"
TARGET = "right"


def base_project() -> dict:
    """样例工程 + 一条 `H.WRITE` `reset` 调用（列在 qaFace 结果段）。"""
    project = ra.load_sample_project()
    document = project["document"]
    document["invocations"] = list(document.get("invocations") or []) + [{
        "id": RESET_ID,
        "flowId": "main",
        "eventId": "qaFace",
        "receiverBinding": {"instanceId": "left", "kind": "material"},
        "methodBinding": {"methodId": "H.WRITE"},
        "parameters": {"fieldPath": FIELD, "operation": "reset"},
    }]
    for event in document.get("events") or []:
        if event.get("id") != "qaFace":
            continue
        segments = dict(event.get("segments") or {})
        result = list(segments.get("resultInvocationIds") or [])
        if RESET_ID not in result:
            result.append(RESET_ID)
        segments["resultInvocationIds"] = result
        event["segments"] = segments
    return project


def material_package(project: dict) -> dict:
    """内嵌快照 → 可保存物料包；加一个 `refKind=card` 的实例来源字段。"""
    snapshot = copy.deepcopy((project.get("materialImports") or [{}])[0])
    package = rd._snapshot_as_package(snapshot, "1.1.0")
    package["revision"] = int(package.get("revision") or 0) + 1
    for one in package["materials"]:
        if one.get("id") != CARD_DEFINITION:
            continue
        attributes = one["body"]["cardAttributes"]
        attributes[FIELD] = {"type": "ref", "refKind": "card",
                             "source": "instance", "default": "left"}
    return package


class ResetBindingTests(unittest.TestCase):
    """一条真实候选的绑定 + 存盘重开，以及两类拒绝对照。"""

    def setUp(self) -> None:
        self.project = base_project()
        self.package = material_package(self.project)

    def test_bind_real_candidate_and_reopen(self) -> None:
        """真实候选绑定成功，存盘重开保留绑定与 reset 授权。"""
        result = mrr.set_reference_reset(
            self.package, CARD_DEFINITION, FIELD, self.project,
            RESET_ID, TARGET)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        decl = self._declaration(result.package)
        self.assertEqual(decl.get("resets"), {RESET_ID: TARGET})
        self.assertIn("reset", decl["writes"]["H.WRITE"])
        # 不动当前值
        self.assertEqual(decl.get("default"), "left", "绑定不能改当前 default")

        with tempfile.TemporaryDirectory(prefix="m005-rst_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(result.package, target)
            self.assertTrue(saved.ok, [d.message for d in saved.diagnostics])
            reopened = md.read_material_package(
                target.read_text(encoding="utf-8"))
            self.assertTrue(reopened.ok,
                            [d.message for d in reopened.diagnostics])
        decl = self._declaration(reopened.package)
        self.assertEqual(decl.get("resets"), {RESET_ID: TARGET},
                         "绑定要活过重开")
        self.assertIn("reset", decl["writes"]["H.WRITE"])

    def test_already_authorized_not_duplicated(self) -> None:
        """已有 reset 授权时不重复添加。"""
        package = copy.deepcopy(self.package)
        self._declaration(package)["writes"] = {"H.WRITE": ["reset", "set"]}
        result = mrr.set_reference_reset(
            package, CARD_DEFINITION, FIELD, self.project, RESET_ID, TARGET)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        operations = self._declaration(result.package)["writes"]["H.WRITE"]
        self.assertEqual(operations.count("reset"), 1, "不能出现两个 reset")
        self.assertIn("set", operations, "其它授权要保留")

    def test_mismatched_invocation_rejected(self) -> None:
        """不是该字段候选的调用 → 拒绝并定位。"""
        result = mrr.set_reference_reset(
            self.package, CARD_DEFINITION, FIELD, self.project,
            "noSuchCall", TARGET)
        self.assertFalse(result.ok)
        self.assertIsNone(result.package)
        self.assertIn("候选", result.diagnostics[0].message)

    def test_call_for_other_field_rejected(self) -> None:
        """调用存在但 `fieldPath` 指向别的字段 → 不是本字段的候选。

        用**另一个 `refKind=card` 字段**（`buddy2`）来测：否则会先被 refKind
        门拦下，测不到候选匹配这一段。
        """
        package = copy.deepcopy(self.package)
        for one in package["materials"]:
            if one.get("id") == CARD_DEFINITION:
                one["body"]["cardAttributes"]["buddy2"] = {
                    "type": "ref", "refKind": "card", "source": "instance",
                    "default": "left"}
        result = mrr.set_reference_reset(
            package, CARD_DEFINITION, "buddy2", self.project,
            RESET_ID, TARGET)
        self.assertFalse(result.ok)
        self.assertIn("候选", result.diagnostics[0].message)

    def test_missing_target_rejected(self) -> None:
        """目标卡实例不存在 → 拒绝，不能凭文字 id 接受。"""
        before = json.dumps(self.package, sort_keys=True, ensure_ascii=False)
        result = mrr.set_reference_reset(
            self.package, CARD_DEFINITION, FIELD, self.project,
            RESET_ID, "ghost")
        self.assertFalse(result.ok)
        self.assertIsNone(result.package)
        self.assertIn("目标卡实例", result.diagnostics[0].message)
        self.assertEqual(before, json.dumps(self.package, sort_keys=True,
                                            ensure_ascii=False),
                         "拒绝时输入包不变")

    def test_wrong_ref_kind_rejected(self) -> None:
        """本片只接 `refKind=card`。"""
        result = mrr.set_reference_reset(
            self.package, CARD_DEFINITION, "home", self.project,
            RESET_ID, TARGET)
        self.assertFalse(result.ok)
        self.assertIn("refKind", result.diagnostics[0].message)

    def test_set_field_rejected(self) -> None:
        """本片只绑定单值；集合重置留后续。"""
        result = mrr.set_reference_reset(
            self.package, CARD_DEFINITION, "berth", self.project,
            RESET_ID, TARGET)
        self.assertFalse(result.ok)
        self.assertIn("单值", result.diagnostics[0].message)

    def test_missing_field_rejected(self) -> None:
        result = mrr.set_reference_reset(
            self.package, CARD_DEFINITION, "nope", self.project,
            RESET_ID, TARGET)
        self.assertFalse(result.ok)
        self.assertIn("只改已有的", result.diagnostics[0].message)

    def test_other_invocation_values_preserved(self) -> None:
        """同字段其它调用已配的重置值保留。"""
        package = copy.deepcopy(self.package)
        self._declaration(package)["resets"] = {"otherCall": "left"}
        result = mrr.set_reference_reset(
            package, CARD_DEFINITION, FIELD, self.project, RESET_ID, TARGET)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        self.assertEqual(self._declaration(result.package)["resets"],
                         {"otherCall": "left", RESET_ID: TARGET})

    def _declaration(self, package: dict) -> dict:
        for one in package["materials"]:
            if one.get("id") == CARD_DEFINITION:
                return one["body"]["cardAttributes"][FIELD]
        raise AssertionError(f"没有物料 {CARD_DEFINITION}")


class ResetRemoveTests(unittest.TestCase):
    """M005-RESET-REMOVE-C504：解除一条重置绑定。

    具名：*按 C504 仅验解除绑定保留其他项、删除末项重开及不存在键拒绝。*

    与绑定入口的两处**有意**差别：不查候选（可清理来源工程里已不存在的旧调用）；
    **不动** `reset` 权限（解除绑定 ≠ 撤销权限）。
    """

    def setUp(self) -> None:
        self.project = base_project()
        self.package = material_package(self.project)

    def _bound(self, invocations=("callA", "callB")) -> dict:
        """造一个带多条绑定的物料包（含 reset 授权）。"""
        package = copy.deepcopy(self.package)
        for one in package["materials"]:
            if one.get("id") != CARD_DEFINITION:
                continue
            attributes = one["body"]["cardAttributes"]
            attributes[FIELD]["resets"] = {
                key: TARGET for key in invocations}
            attributes[FIELD]["writes"] = {"H.WRITE": ["reset", "set"]}
        return package

    def test_remove_one_of_two_keeps_other(self) -> None:
        """两条绑定删掉一条，另一条、默认值与授权都保留。"""
        package = self._bound()
        result = mrr.remove_reference_reset(
            package, CARD_DEFINITION, FIELD, "callA")
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        decl = self._declaration(result.package)
        self.assertEqual(decl.get("resets"), {"callB": TARGET},
                         "只该删掉 callA")
        self.assertEqual(decl.get("default"), "left", "默认值不能动")
        self.assertEqual(decl["writes"], {"H.WRITE": ["reset", "set"]},
                         "解除绑定不等于撤销权限")

    def test_remove_last_drops_empty_resets_and_reopens(self) -> None:
        """删掉最后一条后去掉空 `resets`，并活过存盘重开。"""
        package = self._bound(("only",))
        result = mrr.remove_reference_reset(
            package, CARD_DEFINITION, FIELD, "only")
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        decl = self._declaration(result.package)
        self.assertNotIn("resets", decl, "空的 resets 不该留着")
        self.assertIn("writes", decl, "权限要保留")

        with tempfile.TemporaryDirectory(prefix="m005-rm_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(result.package, target)
            self.assertTrue(saved.ok, [d.message for d in saved.diagnostics])
            reopened = md.read_material_package(
                target.read_text(encoding="utf-8"))
            self.assertTrue(reopened.ok,
                            [d.message for d in reopened.diagnostics])
        decl = self._declaration(reopened.package)
        self.assertNotIn("resets", decl, "重开后仍不该有 resets")
        self.assertEqual(decl["writes"], {"H.WRITE": ["reset", "set"]})
        self.assertEqual(decl.get("default"), "left")

    def test_missing_binding_rejected(self) -> None:
        """绑定不存在 → 具名诊断，原包不变。"""
        package = self._bound(("callA",))
        before = json.dumps(package, sort_keys=True, ensure_ascii=False)
        result = mrr.remove_reference_reset(
            package, CARD_DEFINITION, FIELD, "noSuchCall")
        self.assertFalse(result.ok)
        self.assertIsNone(result.package)
        self.assertIn("没有调用", result.diagnostics[0].message)
        self.assertEqual(before, json.dumps(package, sort_keys=True,
                                            ensure_ascii=False),
                         "拒绝时输入包不变")

    def test_stale_invocation_can_be_cleaned(self) -> None:
        """来源工程里已不存在的旧调用也能清理（不查候选）。"""
        package = self._bound(("oldCall", "callA"))
        # 工程里只有 resetBuddy 这条候选，oldCall 已不在工程中
        result = mrr.remove_reference_reset(
            package, CARD_DEFINITION, FIELD, "oldCall")
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        self.assertEqual(self._declaration(result.package).get("resets"),
                         {"callA": TARGET})

    def test_other_field_untouched(self) -> None:
        """别的字段的绑定不受影响。"""
        package = self._bound()
        for one in package["materials"]:
            if one.get("id") != CARD_DEFINITION:
                continue
            attributes = one["body"]["cardAttributes"]
            attributes["buddy2"] = {"type": "ref", "refKind": "card",
                                    "source": "instance", "default": "left",
                                    "resets": {"keepMe": "right"}}
        result = mrr.remove_reference_reset(
            package, CARD_DEFINITION, FIELD, "callA")
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        self.assertEqual(
            self._declaration(result.package, "buddy2").get("resets"),
            {"keepMe": "right"})

    def test_wrong_ref_kind_rejected(self) -> None:
        result = mrr.remove_reference_reset(
            self.package, CARD_DEFINITION, "home", "any")
        self.assertFalse(result.ok)
        self.assertIn("refKind", result.diagnostics[0].message)

    def test_set_field_rejected(self) -> None:
        result = mrr.remove_reference_reset(
            self.package, CARD_DEFINITION, "berth", "any")
        self.assertFalse(result.ok)
        self.assertIn("单值", result.diagnostics[0].message)

    def test_missing_field_rejected(self) -> None:
        result = mrr.remove_reference_reset(
            self.package, CARD_DEFINITION, "nope", "any")
        self.assertFalse(result.ok)
        self.assertIn("只改已有的", result.diagnostics[0].message)

    def _declaration(self, package: dict, field: str = FIELD) -> dict:
        for one in package["materials"]:
            if one.get("id") == CARD_DEFINITION:
                return one["body"]["cardAttributes"][field]
        raise AssertionError(f"没有物料 {CARD_DEFINITION}")


if __name__ == "__main__":
    unittest.main()
