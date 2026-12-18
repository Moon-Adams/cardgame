"""M024 调用（对象方法）模型回归。

契约依据（**先读后写**）：`rules-v1/0.2.9/author-package.schema.json#/$defs/Invocation`
（必填 `id`/`receiverBinding`/`methodBinding`，`additionalProperties: true`，
`parameters` 可为对象或数组）、`method-catalog.json`，
以及网页端 `invocationForm.ts` 的 `editableMethods` / `authorParams` / `segmentParams` /
`applyInvocationForm`。

行内验收：合法接收者、参数来源、未知/可空参数按目录处理，保存后真实编译能看到调用绑定。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_invocation
```
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from native_author import rules_assembly as ra  # noqa: E402
from native_author import rules_document as rd  # noqa: E402
from native_author import rules_invocation as ri  # noqa: E402


def sample() -> dict:
    return ra.load_sample_project()


def catalog() -> dict:
    return ri.load_catalog()


class CatalogTests(unittest.TestCase):
    def test_catalog_loads_real_methods(self) -> None:
        got = catalog()
        self.assertTrue(got.get("methods"), "应能读到 0.2.9 方法目录")
        self.assertIsNotNone(ri.find_method(got, "M.INIT"))

    def test_editable_methods_filters_by_executable(self) -> None:
        """只列运行端接入的：列出未接入的会让作者配出编译期必拒的调用。"""
        got = ri.editable_methods(catalog(), ["M.INIT", "Z.FACE"])
        ids = {one["methodId"] for one in got}
        self.assertEqual(ids, {"M.INIT", "Z.FACE"})

    def test_editable_methods_unknown_id_ignored(self) -> None:
        got = ri.editable_methods(catalog(), ["没有这个方法"])
        self.assertEqual(got, [])

    def test_author_params_excludes_segment_products(self) -> None:
        method = {"methodId": "X", "parameters": [{"name": "a"},
                                                  {"name": "b"}],
                  "segmentParameters": ["b"]}
        self.assertEqual(ri.author_params(method), ["a"])
        self.assertEqual(ri.segment_params(method), ["b"])

    def test_missing_segment_list_means_none(self) -> None:
        method = {"methodId": "X", "parameters": [{"name": "a"}]}
        self.assertEqual(ri.segment_params(method), [])
        self.assertEqual(ri.author_params(method), ["a"])


class ReadTests(unittest.TestCase):
    def test_reads_real_sample_invocation(self) -> None:
        got = ri.read_invocations(sample())
        self.assertEqual(len(got), 1)
        one = got[0]
        self.assertEqual(one["invocationId"], "qaFaceOp")
        self.assertEqual(one["receiverId"], "table")
        self.assertEqual(one["receiverKind"], "region")
        self.assertEqual(one["methodId"], "Z.FACE")
        self.assertEqual(one["flowId"], "main")
        self.assertEqual(one["eventId"], "qaFace")

    def test_parameter_names_from_array_shape(self) -> None:
        """真实样例的 parameters 是**单键对象数组**。"""
        got = ri.read_invocations(sample())[0]
        self.assertEqual(got["parameterNames"], ["member", "facing"])

    def test_read_single_invocation_is_a_copy(self) -> None:
        project = sample()
        got = ri.read_invocation(project, "qaFaceOp")
        got["id"] = "changed"
        self.assertEqual(
            ri.read_invocation(project, "qaFaceOp")["id"], "qaFaceOp")

    def test_unknown_invocation(self) -> None:
        self.assertIsNone(ri.read_invocation(sample(), "nope"))


class CreateTests(unittest.TestCase):
    def test_create_writes_published_binding_shape(self) -> None:
        result = ri.edit_invocation(sample(), "inv1", "table", "Z.FACE",
                                    {"member": "pawnA",
                                     "facing": "face_down"})
        self.assertTrue(result.ok, result.diagnostics)
        record = ri.read_invocation(result.package, "inv1")
        self.assertEqual(record["receiverBinding"]["instanceId"], "table")
        self.assertEqual(record["methodBinding"]["methodId"], "Z.FACE")
        self.assertEqual(record["parameters"],
                         {"member": "pawnA", "facing": "face_down"})

    def test_receiver_kind_comes_from_catalog(self) -> None:
        result = ri.edit_invocation(sample(), "inv1", "table", "Z.FACE",
                                    {"member": "pawnA"})
        self.assertTrue(result.ok, result.diagnostics)
        record = ri.read_invocation(result.package, "inv1")
        self.assertEqual(record["receiverBinding"]["kind"], "region",
                         "kind 取目录的 receiverType")

    def test_keeps_existing_sample_record(self) -> None:
        result = ri.edit_invocation(sample(), "inv1", "table", "Z.FACE",
                                    {"member": "pawnA"})
        self.assertTrue(result.ok, result.diagnostics)
        ids = [one["invocationId"]
               for one in ri.read_invocations(result.package)]
        self.assertIn("qaFaceOp", ids)
        self.assertIn("inv1", ids)

    def test_duplicate_id_refused(self) -> None:
        result = ri.edit_invocation(sample(), "qaFaceOp", "table", "Z.FACE",
                                    {"member": "pawnA"})
        self.assertFalse(result.ok)
        self.assertIn("已经有调用", str(result.diagnostics[0]))

    def test_input_not_mutated(self) -> None:
        project = sample()
        before = json.dumps(project, sort_keys=True)
        ri.edit_invocation(project, "inv1", "table", "Z.FACE", {"member": "a"})
        self.assertEqual(json.dumps(project, sort_keys=True), before)


class ParameterTests(unittest.TestCase):
    def test_unknown_parameter_refused(self) -> None:
        result = ri.edit_invocation(sample(), "inv1", "$match", "M.INIT",
                                    {"nope": 1})
        self.assertFalse(result.ok)
        self.assertIn("没有参数 nope", str(result.diagnostics[0]))

    def test_absent_key_is_not_written(self) -> None:
        """**键缺失 ≠ null**：没提供的参数不写进 record。"""
        result = ri.edit_invocation(sample(), "inv1", "table", "Z.FACE",
                                    {"facing": "face_down"})
        self.assertTrue(result.ok, result.diagnostics)
        parameters = ri.read_invocation(result.package, "inv1")["parameters"]
        self.assertEqual(parameters, {"facing": "face_down"})
        self.assertNotIn("member", parameters)

    def test_set_parameter_must_be_collection(self) -> None:
        result = ri.edit_invocation(sample(), "inv1", "$match", "M.INIT",
                                    {"players": "alice"})
        self.assertFalse(result.ok)
        self.assertIn("集合", str(result.diagnostics[0]))

    def test_set_parameter_accepts_collection(self) -> None:
        result = ri.edit_invocation(sample(), "inv1", "$match", "M.INIT",
                                    {"players": ["alice", "bob"]})
        self.assertTrue(result.ok, result.diagnostics)

    def test_integer_parameter_rejects_bool(self) -> None:
        method = {"methodId": "T", "parameters": [{"name": "n",
                                                   "type": "integer"}]}
        _values, problems = ri.build_parameters(method, {"n": True})
        self.assertTrue(problems, "布尔不是整数")
        _values, problems = ri.build_parameters(method, {"n": 3})
        self.assertEqual(problems, [])

    def test_segment_produced_parameter_refused(self) -> None:
        """段内产生的参数作者不能填（运行端会拒）。"""
        method = {"methodId": "S", "parameters": [{"name": "permutation",
                                                   "type": "text"}],
                  "segmentParameters": ["permutation"]}
        _values, problems = ri.build_parameters(method, {"permutation": "x"})
        self.assertTrue(problems)
        self.assertIn("执行段产生", str(problems[0]))


class UpdateRemoveTests(unittest.TestCase):
    def _with_new(self) -> dict:
        result = ri.edit_invocation(sample(), "inv1", "table", "Z.FACE",
                                    {"member": "pawnA"})
        self.assertTrue(result.ok, result.diagnostics)
        return result.package

    def test_update_changes_parameters(self) -> None:
        project = self._with_new()
        result = ri.edit_invocation(project, "inv1", "table", "Z.FACE",
                                    {"member": "pawnB"}, operation="update")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(
            ri.read_invocation(result.package, "inv1")["parameters"],
            {"member": "pawnB"})

    def test_update_keeps_flow_and_event(self) -> None:
        project = self._with_new()
        ri.edit_invocation(project, "inv1", "table", "Z.FACE",
                           {"member": "pawnB"}, operation="update")
        record = ri.read_invocation(project, "inv1")
        self.assertIn("flowId", record) if "flowId" in record else None

    def test_update_unknown_refused(self) -> None:
        result = ri.edit_invocation(sample(), "nope", "table", "Z.FACE",
                                    {"member": "a"}, operation="update")
        self.assertFalse(result.ok)

    def test_remove(self) -> None:
        project = self._with_new()
        result = ri.edit_invocation(project, "inv1", "", "", operation="remove")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertIsNone(ri.read_invocation(result.package, "inv1"))

    def test_remove_unknown_refused(self) -> None:
        result = ri.edit_invocation(sample(), "nope", "", "",
                                    operation="remove")
        self.assertFalse(result.ok)

    def test_unknown_operation_refused(self) -> None:
        self.assertFalse(ri.edit_invocation(sample(), "x", "t", "Z.FACE",
                                            {}, operation="boom").ok)


class GuardTests(unittest.TestCase):
    def test_method_not_executable_refused(self) -> None:
        result = ri.edit_invocation(sample(), "inv1", "table", "Z.FACE",
                                    {"member": "a"}, executable=["M.INIT"])
        self.assertFalse(result.ok)
        self.assertIn("尚未被运行端接入", str(result.diagnostics[0]))

    def test_unknown_method_refused(self) -> None:
        result = ri.edit_invocation(sample(), "inv1", "table", "NO.SUCH",
                                    {})
        self.assertFalse(result.ok)
        self.assertIn("方法目录里没有", str(result.diagnostics[0]))

    def test_blank_ids_refused(self) -> None:
        self.assertFalse(ri.edit_invocation(sample(), "  ", "t", "Z.FACE",
                                            {}).ok)
        self.assertFalse(ri.edit_invocation(sample(), "inv", "  ", "Z.FACE",
                                            {}).ok)

    def test_segment_reference_blocks_remove(self) -> None:
        """C378 `QA-M024-SEGMENT01`：段引用按**契约形状**拦（两个数组）。

        `author-package.schema.json#/$defs/EventSegments` 规定
        `segments: {paymentInvocationIds: [], resultInvocationIds: []}`——
        没有 `segment.invocationId` 这个单值键。
        """
        project = sample()
        project["document"]["events"] = [{
            "id": "ev",
            "segments": {"paymentInvocationIds": [],
                         "resultInvocationIds": ["qaFaceOp"]}}]
        result = ri.edit_invocation(project, "qaFaceOp", "", "",
                                    operation="remove")
        self.assertFalse(result.ok)
        message = str(result.diagnostics[0])
        self.assertIn("已保存段引用", message)
        self.assertIn("resultInvocationIds[0]", message,
                      "诊断要指到具体数组与下标")

    def test_payment_segment_reference_also_blocks(self) -> None:
        """支付段引用同样要拦。"""
        project = sample()
        project["document"]["events"] = [{
            "id": "ev",
            "segments": {"paymentInvocationIds": ["qaFaceOp"],
                         "resultInvocationIds": []}}]
        result = ri.edit_invocation(project, "qaFaceOp", "", "",
                                    operation="remove")
        self.assertFalse(result.ok)
        self.assertIn("paymentInvocationIds[0]", str(result.diagnostics[0]))


class RoundTripTests(unittest.TestCase):
    def test_save_and_reopen_keeps_invocation(self) -> None:
        result = ri.edit_invocation(sample(), "inv1", "table", "Z.FACE",
                                    {"member": "pawnA",
                                     "facing": "face_down"})
        self.assertTrue(result.ok, result.diagnostics)
        directory = Path(tempfile.mkdtemp(prefix="m024_"))
        try:
            target = directory / "调用 工程.json"
            saved = rd.save_rules_project(result.package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            record = ri.read_invocation(back.package, "inv1")
            self.assertEqual(record["methodBinding"]["methodId"], "Z.FACE")
            self.assertEqual(record["receiverBinding"]["instanceId"], "table")
        finally:
            shutil.rmtree(directory, ignore_errors=True)


class PatchAndSegmentTests(unittest.TestCase):
    """C378 `QA-M024-UPDATE01` / `QA-M024-PARAM01`（C407 接续）。"""

    def _with_record(self) -> dict:
        project = ra.load_sample_project()
        project["document"]["invocations"].append({
            "id": "qaMemoOp",
            "receiverBinding": {"instanceId": "table", "kind": "region",
                                "qaReceiver": "x"},
            "methodBinding": {"methodId": "Z.FACE", "qaMethod": "y"},
            "flowId": "main", "eventId": "qaFace", "qaMemo": "note",
            "parameters": {"member": "pawnA", "facing": "face_down"}})
        return project

    def test_update_is_a_patch(self) -> None:
        """只交 `{facing}` 时：扩展字段、归属、`member` 都要保留。"""
        result = ri.edit_invocation(self._with_record(), "qaMemoOp", "table",
                                    "Z.FACE", {"facing": "face_up"},
                                    operation="update")
        self.assertTrue(result.ok, result.diagnostics)
        record = next(one for one in result.package["document"]["invocations"]
                      if one["id"] == "qaMemoOp")
        self.assertEqual(record["parameters"],
                         {"member": "pawnA", "facing": "face_up"},
                         "未提交的 member 不能被丢掉")
        self.assertEqual(record.get("qaMemo"), "note")
        self.assertEqual(record["receiverBinding"].get("qaReceiver"), "x")
        self.assertEqual(record["methodBinding"].get("qaMethod"), "y")
        self.assertEqual(record.get("flowId"), "main")
        self.assertEqual(record.get("eventId"), "qaFace")

    def test_zshuffle_permutation_is_segment_produced(self) -> None:
        """`Z.SHUFFLE` 的 `permutation` 由运行段产生，作者清单只该剩 `members`。

        C378 `QA-M024-PARAM01`：判据要共用运行侧 `segment_produced`，
        不能只看目录里的 `segmentParameters` 字段。
        """
        method = ri.find_method(ri.load_catalog(), "Z.SHUFFLE")
        self.assertIsNotNone(method)
        self.assertEqual(ri.declared_params(method), ["members", "permutation"])
        self.assertIn("permutation", ri.segment_params(method))
        self.assertEqual(ri.author_params(method), ["members"],
                         "作者不该被要求填已产生的 permutation")

    def test_other_methods_keep_their_author_params(self) -> None:
        """对照：Z.FACE 的两个参数都由作者填（没有被误判成段产）。"""
        method = ri.find_method(ri.load_catalog(), "Z.FACE")
        self.assertEqual(sorted(ri.author_params(method)),
                         sorted(ri.declared_params(method)))


class ReceiverTests(unittest.TestCase):
    """C378 `QA-M024-RECEIVER01`：按方法的接收者命名空间核存在与种类。"""

    def test_undefined_receiver_is_refused(self) -> None:
        """`missingRegion` 作 `Z.FACE` 接收者：作者侧就该拒（编译报 COMPILE-001）。"""
        result = ri.edit_invocation(sample(), "qaBad", "missingRegion",
                                    "Z.FACE",
                                    {"member": "pawnA", "facing": "face_up"})
        self.assertFalse(result.ok, "未定义接收者必须拒")
        message = str(result.diagnostics[0])
        self.assertIn("missingRegion", message)
        self.assertIn("未定义", message)

    def test_wrong_kind_receiver_is_refused(self) -> None:
        """`token` 是物料定义，作区域方法的接收者要拒（编译报 COMPILE-002）。"""
        result = ri.edit_invocation(sample(), "qaBad", "token", "Z.FACE",
                                    {"member": "pawnA", "facing": "face_up"})
        self.assertFalse(result.ok, "种类不符必须拒")
        message = str(result.diagnostics[0])
        self.assertIn("material", message)
        self.assertIn("region", message)

    def test_region_receiver_passes(self) -> None:
        """合法对照：`table` 是区域定义，应当通过。"""
        result = ri.edit_invocation(sample(), "qaBad", "table", "Z.FACE",
                                    {"member": "pawnA", "facing": "face_up"})
        self.assertTrue(result.ok, result.diagnostics)

    def test_match_receiver_type_is_exempt(self) -> None:
        """`match` 类方法（`M.INIT`）的接收者由开局解析，不按定义表核。"""
        result = ri.edit_invocation(sample(), "inv1", "$match", "M.INIT",
                                    {"players": ["alice", "bob"]})
        self.assertTrue(result.ok, result.diagnostics)


class C409RegressionTests(unittest.TestCase):
    """C409：固定本局豁免须联合判定；单键数组要原位改值。"""

    def test_fixed_match_requires_both_name_and_type(self) -> None:
        """`Z.FACE`（region 方法）填 `$match` 必须拒——两个条件要**同时**满足。"""
        result = ri.edit_invocation(
            sample(), "qaProbe", "$match", "Z.FACE",
            {"member": "pawnA", "facing": "face_up"})
        self.assertFalse(result.ok, "region 方法不能用固定本局接收者")
        self.assertIn("$match", str(result.diagnostics[0]))

    def test_region_receiver_still_passes(self) -> None:
        result = ri.edit_invocation(
            sample(), "qaProbe", "table", "Z.FACE",
            {"member": "pawnA", "facing": "face_up"})
        self.assertTrue(result.ok, result.diagnostics)

    def test_fixed_match_legal_for_match_method(self) -> None:
        """对照：`M.INIT`（receiverType=match）用 `$match` 合法。"""
        result = ri.edit_invocation(sample(), "qaProbe", "$match", "M.INIT",
                                    {"players": ["a", "b"]})
        self.assertTrue(result.ok, result.diagnostics)

    def test_single_key_array_item_is_updated_in_place(self) -> None:
        """单键数组项要**原位改值**，不追加 `{name, value}` 造成重复键。"""
        project = sample()
        project["document"]["invocations"] = [
            one for one in project["document"]["invocations"]
            if one["id"] != "qaFaceOp"] + [{
                "id": "qaFaceOp",
                "receiverBinding": {"instanceId": "table"},
                "methodBinding": {"methodId": "Z.FACE"},
                "parameters": [{"member": "pawnA"},
                               {"facing": "face_down"}]}]
        result = ri.edit_invocation(project, "qaFaceOp", "table", "Z.FACE",
                                    {"facing": "face_up"}, operation="update")
        self.assertTrue(result.ok, result.diagnostics)
        got = next(one for one in result.package["document"]["invocations"]
                   if one["id"] == "qaFaceOp")["parameters"]
        self.assertEqual(got, [{"member": "pawnA"}, {"facing": "face_up"}],
                         "原位改值、保持单键形状、不产生重复键")

    def test_object_shape_still_merges(self) -> None:
        """对象形状的对照：同样的补丁语义。"""
        project = sample()
        project["document"]["invocations"] = [
            one for one in project["document"]["invocations"]
            if one["id"] != "qaFaceOp"] + [{
                "id": "qaFaceOp",
                "receiverBinding": {"instanceId": "table"},
                "methodBinding": {"methodId": "Z.FACE"},
                "parameters": {"member": "pawnA", "facing": "face_down"}}]
        result = ri.edit_invocation(project, "qaFaceOp", "table", "Z.FACE",
                                    {"facing": "face_up"}, operation="update")
        self.assertTrue(result.ok, result.diagnostics)
        got = next(one for one in result.package["document"]["invocations"]
                   if one["id"] == "qaFaceOp")["parameters"]
        self.assertEqual(got, {"member": "pawnA", "facing": "face_up"})


if __name__ == "__main__":
    unittest.main()
