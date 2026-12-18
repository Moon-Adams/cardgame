"""M015 玩家与区域定义回归（模型层）。

行内验收：空工程**新增、修改、移除**玩家和区域；**容量非法与删除在用对象定位字段**；
合法保存重开。

契约依据（网页端 `definitionForm.ts` / `capacitySelection.ts` + 冻结 0.2.9）：
- 玩家 `{kind:"player", id, fields:[...]}`；区域 `{kind:"region", id, fields:["members"],
  body:{capacities:{members}}}`；
- 容量 = **非负安全整数**，`0` 有意义；**缺失不补默认、非法不修正**；
- **可见性**在 0.2.9 冻结契约里没有该字段（只出现在 presentation 模块），本模块不发明。

页控件在规则窗，按行文「待规则窗取得写权接入」，本文件不测窗口。
"""
from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from native_author import rules_assembly as ra  # noqa: E402
from native_author import rules_definitions as rdf  # noqa: E402
from native_author import rules_document as rd  # noqa: E402


def project() -> dict:
    return rd.new_rules_project()


class CreateTests(unittest.TestCase):
    def test_create_region_with_capacity(self) -> None:
        result = rdf.edit_definition(project(), "region", "table",
                                     {"capacity": 4}, operation="create")
        self.assertTrue(result.ok, result.diagnostics)
        regions = {one["definitionId"]: one
                   for one in rdf.read_definitions(result.package, "region")}
        self.assertEqual(regions["table"]["capacity"], 4)
        self.assertTrue(regions["table"]["capacityEditable"])

    def test_create_player_with_fields(self) -> None:
        result = rdf.edit_definition(project(), "player", "alice",
                                     {"fields": ["score"]}, operation="create")
        self.assertTrue(result.ok, result.diagnostics)
        players = rdf.read_definitions(result.package, "player")
        self.assertEqual(players[0]["definitionId"], "alice")
        self.assertEqual(players[0]["fields"], ["score"])

    def test_capacity_zero_is_legal(self) -> None:
        result = rdf.edit_definition(project(), "region", "zero",
                                     {"capacity": 0}, operation="create")
        self.assertTrue(result.ok, result.diagnostics)
        regions = {one["definitionId"]: one
                   for one in rdf.read_definitions(result.package, "region")}
        self.assertEqual(regions["zero"]["capacity"], 0)

    def test_negative_capacity_rejected(self) -> None:
        result = rdf.edit_definition(project(), "region", "bad",
                                     {"capacity": -1}, operation="create")
        self.assertFalse(result.ok)
        self.assertIn("非负安全整数", str(result.diagnostics[0]))

    def test_empty_capacity_rejected(self) -> None:
        result = rdf.edit_definition(project(), "region", "bad",
                                     {"capacity": ""}, operation="create")
        self.assertFalse(result.ok)
        self.assertIn("不能为空", str(result.diagnostics[0]))

    def test_duplicate_id_rejected(self) -> None:
        base = project()
        first = rdf.edit_definition(base, "region", "table",
                                    {"capacity": 1}, operation="create")
        self.assertTrue(first.ok, first.diagnostics)
        again = rdf.edit_definition(first.package, "player", "table", {},
                                    operation="create")
        self.assertFalse(again.ok)
        self.assertIn("已存在", str(again.diagnostics[0]))

    def test_blank_id_rejected(self) -> None:
        self.assertFalse(rdf.edit_definition(project(), "region", "  ",
                                             {"capacity": 1},
                                             operation="create").ok)

    def test_illegal_kind_rejected(self) -> None:
        result = rdf.edit_definition(project(), "material", "x", {},
                                     operation="create")
        self.assertFalse(result.ok)
        self.assertIn("类别必须是", str(result.diagnostics[0]))


class EmptyCapacityTests(unittest.TestCase):
    """缺失/非法原值：**不补默认、不修正**，只如实标不可编辑并给原因。"""

    def test_missing_capacity_is_listed_not_editable(self) -> None:
        base = project()
        regions = {one["definitionId"]: one
                   for one in rdf.read_definitions(base, "region")}
        self.assertTrue(regions, "内置样例本来就有区域")
        for one in regions.values():
            self.assertIsNone(one["capacity"])
            self.assertFalse(one["capacityEditable"])
            self.assertIn("不补默认值", one["capacityReason"])

    def test_set_capacity_on_missing_rejected(self) -> None:
        base = project()
        target = next(one["definitionId"]
                      for one in rdf.read_definitions(base, "region"))
        result = rdf.edit_definition(base, "region", target,
                                     {"capacity": 3}, operation="set_capacity")
        self.assertFalse(result.ok)
        self.assertIn("不补默认值", str(result.diagnostics[0]))

    def test_illegal_original_capacity_not_fixed(self) -> None:
        base = project()
        created = rdf.edit_definition(base, "region", "table",
                                      {"capacity": 4}, operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        broken = copy.deepcopy(created.package)
        for one in broken["document"]["definitions"]:
            if one.get("id") == "table":
                one["body"]["capacities"]["members"] = "4"
        regions = {one["definitionId"]: one
                   for one in rdf.read_definitions(broken, "region")}
        self.assertFalse(regions["table"]["capacityEditable"])
        self.assertIn("不修正非法原值", regions["table"]["capacityReason"])
        result = rdf.edit_definition(broken, "region", "table",
                                     {"capacity": 8}, operation="set_capacity")
        self.assertFalse(result.ok, "非法原值不许被静默修正")


class SetCapacityTests(unittest.TestCase):
    def setUp(self) -> None:
        created = rdf.edit_definition(project(), "region", "table",
                                      {"capacity": 4}, operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        self.package = created.package

    def test_update_capacity(self) -> None:
        result = rdf.edit_definition(self.package, "region", "table",
                                     {"capacity": 6}, operation="set_capacity")
        self.assertTrue(result.ok, result.diagnostics)
        regions = {one["definitionId"]: one
                   for one in rdf.read_definitions(result.package, "region")}
        self.assertEqual(regions["table"]["capacity"], 6)

    def test_player_has_no_capacity(self) -> None:
        with_player = rdf.edit_definition(self.package, "player", "alice", {},
                                          operation="create")
        self.assertTrue(with_player.ok, with_player.diagnostics)
        result = rdf.edit_definition(with_player.package, "player", "alice",
                                     {"capacity": 1}, operation="set_capacity")
        self.assertFalse(result.ok)


    def test_kind_mismatch_rejected(self) -> None:
        result = rdf.edit_definition(self.package, "player", "table",
                                     {"capacity": 1}, operation="set_capacity")
        self.assertFalse(result.ok)
        self.assertIn("不能按 player 编辑", str(result.diagnostics[0]))

    def test_input_not_mutated(self) -> None:
        before = json.dumps(self.package, sort_keys=True)
        rdf.edit_definition(self.package, "region", "table",
                            {"capacity": 9}, operation="set_capacity")
        self.assertEqual(json.dumps(self.package, sort_keys=True), before)
class CapacityTextTests(unittest.TestCase):
    """C369 `QA-M015-CAP01`：容量文本口径对齐旧网页 `Number()`。"""

    def setUp(self) -> None:
        created = rdf.edit_definition(project(), "region", "arena",
                                      {"capacity": 0}, operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        self.package = created.package

    def _set(self, raw) -> tuple[bool, object]:
        result = rdf.edit_definition(self.package, "region", "arena",
                                     {"capacity": raw}, operation="set_capacity")
        if not result.ok:
            return False, result
        regions = {one["definitionId"]: one
                   for one in rdf.read_definitions(result.package, "region")}
        return True, regions["arena"]["capacity"]

    def test_integral_decimal_text_is_accepted(self) -> None:
        """`3.0` 是整值小数 → 整数 3（网页 `Number("3.0")`）。"""
        ok, value = self._set("3.0")
        self.assertTrue(ok, value)
        self.assertEqual(value, 3)

    def test_exponent_text_is_accepted(self) -> None:
        """`1e3` → 1000。"""
        ok, value = self._set("1e3")
        self.assertTrue(ok, value)
        self.assertEqual(value, 1000)

    def test_underscored_digit_text_is_rejected(self) -> None:
        """`1_0` 在网页是 NaN；Python 的 int()/float() 会当 10，必须拒。"""
        ok, result = self._set("1_0")
        self.assertFalse(ok, "下划线数字必须拒")
        self.assertIsNone(result.package)
        self.assertIn("1_0", str(result.diagnostics[0]))

    def test_fractional_text_is_rejected_not_truncated(self) -> None:
        ok, _result = self._set("1.5")
        self.assertFalse(ok, "不截断、不四舍五入")

    def test_hexadecimal_text_is_accepted(self) -> None:
        """C372：旧网页 `Number("0x10")` 得 16，创建与修改两个入口都要接受。"""
        ok, value = self._set("0x10")
        self.assertTrue(ok, "十六进制容量必须接受")
        self.assertEqual(value, 16)
        created = rdf.edit_definition(project(), "region", "hexa",
                                      {"capacity": "0x10"}, operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        regions = {one["definitionId"]: one
                   for one in rdf.read_definitions(created.package, "region")}
        self.assertEqual(regions["hexa"]["capacity"], 16)

    def test_zero_text_is_legal(self) -> None:
        ok, value = self._set("0")
        self.assertTrue(ok)
        self.assertEqual(value, 0)

    def test_empty_text_is_rejected(self) -> None:
        ok, _result = self._set("")
        self.assertFalse(ok)

    def test_over_safe_integer_text_is_rejected(self) -> None:
        ok, _result = self._set(str(rdf.SAFE_INTEGER + 1))
        self.assertFalse(ok)

    def test_create_accepts_decimal_and_exponent(self) -> None:
        first = rdf.edit_definition(project(), "region", "alpha",
                                    {"capacity": "3.0"}, operation="create")
        self.assertTrue(first.ok, first.diagnostics)
        regions = {one["definitionId"]: one
                   for one in rdf.read_definitions(first.package, "region")}
        self.assertEqual(regions["alpha"]["capacity"], 3)
        second = rdf.edit_definition(first.package, "region", "beta",
                                     {"capacity": "1e3"}, operation="create")
        self.assertTrue(second.ok, second.diagnostics)
        regions = {one["definitionId"]: one
                   for one in rdf.read_definitions(second.package, "region")}
        self.assertEqual(regions["beta"]["capacity"], 1000)


class RenameRemoveTests(unittest.TestCase):
    def setUp(self) -> None:
        created = rdf.edit_definition(project(), "region", "table",
                                      {"capacity": 4}, operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        self.package = created.package

    def test_rename_unreferenced(self) -> None:
        result = rdf.edit_definition(self.package, "region", "table",
                                     {"toId": "board"}, operation="rename")
        self.assertTrue(result.ok, result.diagnostics)
        ids = [one["definitionId"]
               for one in rdf.read_definitions(result.package, "region")]
        self.assertIn("board", ids)
        self.assertNotIn("table", ids)

    def test_rename_to_existing_rejected(self) -> None:
        result = rdf.edit_definition(self.package, "region", "table",
                                     {"toId": "hand"}, operation="rename")
        self.assertFalse(result.ok)
        self.assertIn("已存在", str(result.diagnostics[0]))

    def test_remove_unreferenced(self) -> None:
        result = rdf.edit_definition(self.package, "region", "table",
                                     operation="remove")
        self.assertTrue(result.ok, result.diagnostics)
        ids = [one["definitionId"]
               for one in rdf.read_definitions(result.package, "region")]
        self.assertNotIn("table", ids)

    def test_remove_in_use_locates_field(self) -> None:
        """在用对象不能删，且要**指到具体字段**。"""
        used = copy.deepcopy(self.package)
        used["document"]["initialSetup"] = {
            "cards": [], "materials": [],
            "placements": [{"member": "x", "region": "table",
                            "facing": "face_down"}]}
        result = rdf.edit_definition(used, "region", "table", operation="remove")
        self.assertFalse(result.ok)
        message = str(result.diagnostics[0])
        self.assertIn("正被使用", message)
        self.assertIn("initialSetup.placements[0].region", message,
                      "必须指到作者的哪个字段在引用它")

    def test_rename_in_use_syncs_typed_references(self) -> None:
        """C369 `QA-M015-RENAME01`：在用区域的改名要连同类型化引用一起提交。"""
        used = copy.deepcopy(self.package)
        used["document"]["initialSetup"] = {
            "cards": [], "materials": [],
            "placements": [
                {"member": "pawnA", "region": "table", "facing": "face_down"},
                {"member": "right", "region": "discard", "facing": "face_down"},
                {"member": "left", "region": "table", "facing": "face_down"}]}
        result = rdf.edit_definition(used, "region", "table",
                                     {"toId": "table-new"}, operation="rename")
        self.assertTrue(result.ok, result.diagnostics)
        document = result.package["document"]
        ids = [one["id"] for one in document["definitions"]]
        self.assertIn("table-new", ids)
        self.assertNotIn("table", ids, "原定义 ID 必须消失")
        placements = document["initialSetup"]["placements"]
        self.assertEqual(placements[0]["region"], "table-new")
        self.assertEqual(placements[2]["region"], "table-new")
        self.assertEqual(placements[1], {"member": "right", "region": "discard",
                                         "facing": "face_down"},
                         "其余摆放（含 discard）原样保留")
        self.assertEqual(placements[0]["member"], "pawnA", "成员身份不改")
        self.assertEqual(placements[0]["facing"], "face_down")
        self.assertIn("initialSetup.placements[0].region",
                      result.detail.get("renamed", []))
        self.assertIn("initialSetup.placements[2].region",
                      result.detail.get("renamed", []))

    def test_rename_conflict_keeps_project(self) -> None:
        before = json.dumps(self.package, sort_keys=True)
        result = rdf.edit_definition(self.package, "region", "table",
                                     {"toId": "discard"}, operation="rename")
        self.assertFalse(result.ok, "新 ID 已存在时必须拒")
        self.assertIsNone(result.package)
        self.assertEqual(json.dumps(self.package, sort_keys=True), before)

    def test_unknown_operation_rejected(self) -> None:
        self.assertFalse(rdf.edit_definition(self.package, "region", "table",
                                             {}, operation="boom").ok)


def with_qafac_calls(keep_placements: bool = True) -> dict:
    """内置样例 + 一条 `qaFaceOp` 的区域调用（C373 的真实层级：`document.invocations`）。"""
    package = ra.load_sample_project()
    document = package["document"]
    document["invocations"] = [{
        "id": "qaFaceOp", "flowId": "main", "eventId": "qaFace",
        "receiverBinding": {"kind": "region", "instanceId": "table"},
        "methodBinding": {"methodId": "Z.FACE"},
    }]
    if not keep_placements:
        setup = document["initialSetup"]
        setup["placements"] = [one for one in setup["placements"]
                               if one.get("region") != "table"]
    return package


class InvocationReferenceTests(unittest.TestCase):
    """C372/C373 `QA-M015-RENAME01` / `QA-M015-DELETE01`：调用接收者算真实引用。"""

    def test_rename_syncs_invocation_receiver(self) -> None:
        package = with_qafac_calls()
        result = rdf.edit_definition(package, "region", "table",
                                     {"toId": "table-new"}, operation="rename")
        self.assertTrue(result.ok, result.diagnostics)
        document = result.package["document"]
        binding = document["invocations"][0]["receiverBinding"]
        self.assertEqual(binding["instanceId"], "table-new",
                         "qaFaceOp 的接收者必须跟着改名")
        self.assertEqual(binding["kind"], "region", "种类保持不变")
        self.assertIn("document.invocations[0].receiverBinding.instanceId",
                      result.detail.get("renamed", []))
        self.assertEqual([one["region"]
                          for one in document["initialSetup"]["placements"]],
                         ["table-new", "discard", "table-new"])

    def test_rename_keeps_other_receiver_kinds(self) -> None:
        """别的定义命名空间（如 material）用同名 ID 时不得被改写。"""
        package = with_qafac_calls()
        package["document"]["invocations"].append({
            "id": "cardFlip", "flowId": "main", "eventId": "qaFace",
            "receiverBinding": {"kind": "material", "instanceId": "table"},
            "methodBinding": {"methodId": "T.CARD_FLIP"},
            "parameters": {"facing": "face_down"},
        })
        result = rdf.edit_definition(package, "region", "table",
                                     {"toId": "table-new"}, operation="rename")
        self.assertTrue(result.ok, result.diagnostics)
        invocations = result.package["document"]["invocations"]
        self.assertEqual(invocations[1]["receiverBinding"]["instanceId"], "table",
                         "别的命名空间的同名身份必须保留")

    def test_delete_refused_when_only_invocation_uses_it(self) -> None:
        package = with_qafac_calls(keep_placements=False)
        result = rdf.edit_definition(package, "region", "table", {},
                                     operation="remove")
        self.assertFalse(result.ok, "仅被调用引用的区域不许删")
        self.assertIsNone(result.package)
        message = str(result.diagnostics[0])
        self.assertIn("document.invocations[0].receiverBinding.instanceId", message)

    def test_delete_unreferenced_region_still_allowed(self) -> None:
        package = with_qafac_calls(keep_placements=False)
        created = rdf.edit_definition(package, "region", "spare",
                                      {"capacity": 0}, operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        result = rdf.edit_definition(created.package, "region", "spare", {},
                                     operation="remove")
        self.assertTrue(result.ok, result.diagnostics)


class RoundTripTests(unittest.TestCase):
    def test_save_and_reopen(self) -> None:
        base = rdf.edit_definition(project(), "region", "table",
                                   {"capacity": 4}, operation="create")
        self.assertTrue(base.ok, base.diagnostics)
        with_player = rdf.edit_definition(base.package, "player", "alice",
                                          {"fields": ["score"]},
                                          operation="create")
        self.assertTrue(with_player.ok, with_player.diagnostics)
        import shutil, tempfile
        directory = Path(tempfile.mkdtemp(prefix="defs_"))
        try:
            target = directory / "定义 工程.json"
            saved = rd.save_rules_project(with_player.package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            # read_rules_project 接的是 JSON 文本，不是路径
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        finally:
            shutil.rmtree(directory, ignore_errors=True)
        self.assertTrue(back.ok, back.diagnostics)
        regions = {one["definitionId"]: one
                   for one in rdf.read_definitions(back.package, "region")}
        self.assertEqual(regions["table"]["capacity"], 4)
        players = rdf.read_definitions(back.package, "player")
        self.assertEqual(players[0]["fields"], ["score"])


if __name__ == "__main__":
    unittest.main()
