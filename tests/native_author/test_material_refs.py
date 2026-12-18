"""M005-WRITE-C492 卡牌引用单值与引用集合的写入模型。

具名：*按 C492 验单值及引用集合的实际候选写入与物料文件保存重开，核对同名地点、
错属、类型和容量，拒绝保稿。*

范围（C492 第 2–4 条）：
- 单值 `ref` 写入既有可空 `home`，保留 `nullable`；
- 引用集合 `bounded_set` + `itemType=ref`，双地图同名地点并存、顺序保留；
- 归属按**候选实际值**判：`boardC/port` 错属、`route/port`（定义 ID 当实例）拒绝；
- 类型门：不覆盖其他类型（`cost` 是 integer）、不写 `real_state`；
- 容量与唯一性：超 `maxCount`、重复成员、少于 `minCount` 拒绝；
- 失败时输入包、候选索引、草稿都不变（`package=None`）；
- 用原生 `save_material_package` / `read_material_package` 真实保存重开。

不改 `material_document.WRITABLE_REF_KINDS`（仍为 `("match",)`），
也不改 `validate_typed_default` 的既有范围。

具名运行（C492 第 4 条要求用 `tools/ds_case.py`）：
```powershell
./.venv/Scripts/python.exe -B tools/ds_case.py \
  tests.native_author.test_material_refs.WriteTests.test_single_reference_keeps_nullable ...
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
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md        # noqa: E402
from native_author import material_refs as mr            # noqa: E402
from native_author import rules_assembly as ra            # noqa: E402

#: 1.1.0 物料样例（带 lighthouse_card：cost=integer、home=ref/location/nullable）。
MATERIAL_EXAMPLE = (ROOT / "packages/contracts/schema/native-author/1.1.0"
                    / "examples" / "material.json")

CARD = "lighthouse_card"


def sample_project() -> dict:
    return ra.load_sample_project()


def material_package() -> dict:
    return json.loads(MATERIAL_EXAMPLE.read_text(encoding="utf-8"))


def attributes(package: dict) -> dict:
    for one in package["materials"]:
        if one.get("id") == CARD:
            return one["body"]["cardAttributes"]
    raise AssertionError(f"没有物料 {CARD}")


def location_ref(map_id: str, location_id: str) -> dict:
    return {"mapId": map_id, "locationId": location_id}


class ReadSourceTests(unittest.TestCase):
    """`read_reference_source`：读已保存工程文本，失败保留诊断。"""

    def test_valid_text_reads_package(self) -> None:
        project = sample_project()
        text = json.dumps(project, ensure_ascii=False)
        result = mr.read_reference_source(text)
        self.assertTrue(result.ok, [one.message for one in result.diagnostics])
        self.assertEqual(result.diagnostics, [])
        self.assertIsInstance(result.package, dict)
        self.assertIn("document", result.package)

    def test_read_package_feeds_candidates(self) -> None:
        """读出来的 package 能直接喂候选人（同一份对象形状）。"""
        text = json.dumps(sample_project(), ensure_ascii=False)
        result = mr.read_reference_source(text)
        self.assertTrue(result.ok)
        self.assertEqual(mr.reference_candidates(result.package, "map"),
                         ["boardA", "boardB", "boardC"])

    def test_invalid_text_keeps_diagnostics(self) -> None:
        result = mr.read_reference_source("{not json")
        self.assertFalse(result.ok)
        self.assertIsNone(result.package)
        self.assertEqual(len(result.diagnostics), 1, "诊断要原样保留")
        self.assertEqual(result.diagnostics[0].path, "$")
        self.assertIn("JSON", result.diagnostics[0].message)

    def test_non_text_input_is_rejected_with_diagnostic(self) -> None:
        """非文本输入给具名诊断，不让下游抛原始异常。"""
        for bad in (None, 42, b"{}", ["x"]):
            result = mr.read_reference_source(bad)
            self.assertFalse(result.ok, f"{bad!r} 不该被当成工程文本")
            self.assertIsNone(result.package)
            self.assertTrue(result.diagnostics)
            self.assertIn("规则工程文本",
                          result.diagnostics[0].message)


class ScalarCandidateTests(unittest.TestCase):
    """标量候选：按 kind 从 document 取，保持来源顺序。"""

    def test_region_from_definitions(self) -> None:
        self.assertEqual(mr.reference_candidates(sample_project(), "region"),
                         ["table", "discard"])

    def test_flow_from_flows(self) -> None:
        self.assertEqual(mr.reference_candidates(sample_project(), "flow"),
                         ["main"])

    def test_card_from_initial_setup(self) -> None:
        self.assertEqual(mr.reference_candidates(sample_project(), "card"),
                         ["left", "right"])

    def test_match_is_self(self) -> None:
        self.assertEqual(mr.reference_candidates(sample_project(), "match"),
                         ["self"])

    def test_map_and_pawn_give_instances_not_definitions(self) -> None:
        """`map`/`pawn` 给**实例** id；`route`/`token` 是定义，不作候选。"""
        project = sample_project()
        self.assertEqual(mr.reference_candidates(project, "map"),
                         ["boardA", "boardB", "boardC"])
        self.assertEqual(mr.reference_candidates(project, "pawn"), ["pawnA"])
        for kind in ("map", "pawn"):
            got = mr.reference_candidates(project, kind)
            for definition_id in ("route", "otherRoute", "token"):
                self.assertNotIn(definition_id, got,
                                 f"{kind} 不该把定义 {definition_id} 当实例")

    def test_missing_kinds_do_not_fabricate(self) -> None:
        """样例没有这些项 → 空列表，不补占位。"""
        project = sample_project()
        for kind in ("player", "site_piece", "die", "marker", "resource"):
            self.assertEqual(mr.reference_candidates(project, kind), [],
                             f"{kind} 缺项时不该造候选")

    def test_unknown_kind_is_empty(self) -> None:
        self.assertEqual(mr.reference_candidates(sample_project(), "nonsense"),
                         [])
        self.assertEqual(mr.reference_candidates(sample_project(), ""), [])


class NonPersistableTests(unittest.TestCase):
    """`real_state` 是运行态，不列入可保存候选。"""

    def test_real_state_excluded(self) -> None:
        self.assertEqual(mr.reference_candidates(sample_project(),
                                                 "real_state"), [])
        self.assertIn("real_state", mr.NON_PERSISTABLE_REF_KINDS)


class LocationIdentityTests(unittest.TestCase):
    """同名地点的**双层身份**：靠 mapId 区分，含非首地点。"""

    def test_same_named_locations_keep_both_levels(self) -> None:
        candidates = mr.reference_candidates(sample_project(), "location")
        pairs = {(one["mapId"], one["locationId"]) for one in candidates}
        # boardA 与 boardB 同用 route 定义、地名相同 → 两组都要在
        self.assertIn(("boardA", "port"), pairs)
        self.assertIn(("boardB", "port"), pairs)
        self.assertNotEqual(("boardA", "port"), ("boardB", "port"))
        # 每个候选都必须是**两键**，键名与契约一致
        for one in candidates:
            self.assertEqual(set(one), {"mapId", "locationId"})

    def test_non_first_location_is_available(self) -> None:
        """`port` 是 route 的第二个地点，仍可作候选（不只有第一个）。"""
        candidates = mr.reference_candidates(sample_project(), "location")
        ids = [one["locationId"] for one in candidates]
        self.assertIn("port", ids)
        self.assertNotEqual(ids[0], "port", "port 不该是第一个地点")

    def test_definition_id_is_not_an_instance(self) -> None:
        candidates = mr.reference_candidates(sample_project(), "location")
        maps = {one["mapId"] for one in candidates}
        self.assertEqual(maps, {"boardA", "boardB", "boardC"})
        self.assertNotIn("route", maps, "route 是定义 ID，不能当 mapId")
        self.assertNotIn("otherRoute", maps)

    def test_each_map_contributes_its_own_locations(self) -> None:
        candidates = mr.reference_candidates(sample_project(), "location")
        by_map: dict[str, list[str]] = {}
        for one in candidates:
            by_map.setdefault(one["mapId"], []).append(one["locationId"])
        self.assertEqual(by_map["boardC"], ["elsewhere"],
                         "boardC 用 otherRoute 定义，地点不同")
        self.assertEqual(by_map["boardA"], by_map["boardB"],
                         "boardA/boardB 同定义，地名应相同")


class ReadOnlyTests(unittest.TestCase):
    """枚举候选**不改**工程、不写文件。"""

    def test_candidates_do_not_mutate_project(self) -> None:
        project = sample_project()
        before = json.dumps(project, sort_keys=True, ensure_ascii=False)
        for kind in mr.SCALAR_REF_KINDS:
            mr.reference_candidates(project, kind)
        after = json.dumps(project, sort_keys=True, ensure_ascii=False)
        self.assertEqual(before, after, "枚举候选不能改工程")

    def test_repeated_calls_are_stable(self) -> None:
        project = sample_project()
        first = mr.reference_candidates(project, "location")
        second = mr.reference_candidates(project, "location")
        self.assertEqual(first, second, "重复读取应同序同值")


class WriteTests(unittest.TestCase):
    """写入模型：单值、集合、拒绝、保稿、保存重开。"""

    def setUp(self) -> None:
        self.project = sample_project()
        self.index = mr.reference_index(self.project)
        self.package = material_package()

    # ---- 单值 ----

    def test_single_reference_keeps_nullable(self) -> None:
        """既有可空 `home` 写入真实地点，`nullable` 必须保留。"""
        result = mr.edit_reference(
            self.package, CARD, "home",
            {"type": "ref", "refKind": "location",
             "default": location_ref("boardA", "port")}, self.index)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        got = attributes(result.package)["home"]
        self.assertTrue(got["nullable"], "nullable 权限位要保留")
        self.assertEqual(got["default"], location_ref("boardA", "port"))
        self.assertEqual(got["type"], "ref")
        self.assertEqual(got["refKind"], "location")
        # 原包未被改
        self.assertIsNone(attributes(self.package)["home"]["default"])

    def test_scalar_instance_candidate_writes(self) -> None:
        """标量实例候选（region）也能写入，且新建字段带齐声明。"""
        result = mr.edit_reference(
            self.package, CARD, "homeField",
            {"type": "ref", "refKind": "region", "default": "table"},
            self.index)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        got = attributes(result.package)["homeField"]
        self.assertEqual(got["default"], "table")
        self.assertEqual(got["refKind"], "region")

    # ---- 集合 ----

    def test_new_set_with_dual_map_locations(self) -> None:
        """双地图同名地点并存，且保留输入顺序。"""
        members = [location_ref("boardA", "port"),
                   location_ref("boardB", "port")]
        result = mr.edit_reference(
            self.package, CARD, "posts",
            {"type": "bounded_set", "refKind": "location", "itemType": "ref",
             "maxCount": 3, "default": members}, self.index)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        got = attributes(result.package)["posts"]
        self.assertEqual(got["default"], members, "顺序要保留")
        self.assertEqual(got["itemType"], "ref")
        self.assertEqual(got["maxCount"], 3)

    def test_same_named_locations_distinguished_by_map(self) -> None:
        """boardA/port 与 boardB/port 是两个不同成员，不按地名去重。"""
        result = mr.edit_reference(
            self.package, CARD, "posts",
            {"type": "bounded_set", "refKind": "location", "itemType": "ref",
             "maxCount": 4,
             "default": [location_ref("boardA", "port"),
                         location_ref("boardB", "port"),
                         location_ref("boardA", "camp")]}, self.index)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        self.assertEqual(len(attributes(result.package)["posts"]["default"]), 3,
                         "同名地点按 mapId 区分，不该被去重")

    # ---- 拒绝：归属 ----

    def test_wrong_attribution_rejected(self) -> None:
        """boardC 没有 port；route 是定义 ID 不是实例 —— 两种都拒并定位。"""
        for bad in (location_ref("boardC", "port"), location_ref("route", "port")):
            result = mr.edit_reference(
                self.package, CARD, "home",
                {"type": "ref", "refKind": "location", "default": bad},
                self.index)
            self.assertFalse(result.ok, f"{bad} 不该通过")
            self.assertIsNone(result.package)
            self.assertTrue(result.diagnostics)
            self.assertIn(".home.default", result.diagnostics[0].path)

    def test_stale_candidate_rejected(self) -> None:
        """候选已失效（地图或地点不在当前工程）→ 拒绝并说明失效。"""
        result = mr.edit_reference(
            self.package, CARD, "home",
            {"type": "ref", "refKind": "location",
             "default": location_ref("boardZ", "port")}, self.index)
        self.assertFalse(result.ok)
        self.assertIn("候选", result.diagnostics[0].message)

    def test_empty_candidate_kind_rejected(self) -> None:
        """当前工程没有该类候选时拒绝，而不是写个空值。

        用一个**新字段名**：`home` 已存在且 `refKind=location`，拿它试 `player`
        会先被「只改同 refKind」门拦下，测不到候选为空这条。
        """
        result = mr.edit_reference(
            self.package, CARD, "pilot",
            {"type": "ref", "refKind": "player", "default": "p1"}, self.index)
        self.assertFalse(result.ok)
        self.assertIn("候选", result.diagnostics[0].message)
        self.assertIsNone(result.package)
        # 新字段没有被建出来
        self.assertNotIn("pilot", attributes(self.package))

    # ---- 拒绝：类型与运行态 ----

    def test_type_conflict_rejected(self) -> None:
        """`cost` 是 integer，不能被引用覆盖。"""
        result = mr.edit_reference(
            self.package, CARD, "cost",
            {"type": "ref", "refKind": "location",
             "default": location_ref("boardA", "port")}, self.index)
        self.assertFalse(result.ok)
        self.assertIn("不覆盖其他类型", result.diagnostics[0].message)
        self.assertEqual(attributes(self.package)["cost"],
                         {"type": "integer", "default": 3})

    def test_real_state_not_written(self) -> None:
        """`real_state` 是运行态，不写进物料模板。"""
        result = mr.edit_reference(
            self.package, CARD, "state",
            {"type": "ref", "refKind": "real_state", "default": "x"},
            self.index)
        self.assertFalse(result.ok)
        self.assertIn("运行态", result.diagnostics[0].message)

    def test_explicit_null_deferred(self) -> None:
        """显式 null 的新建/清空留后片：本片明确拒绝，不悄悄忽略。"""
        result = mr.edit_reference(
            self.package, CARD, "home",
            {"type": "ref", "refKind": "location", "default": None}, self.index)
        self.assertFalse(result.ok)
        self.assertIn("留后片", result.diagnostics[0].message)

    # ---- 拒绝：容量与唯一性 ----

    def test_capacity_enforced(self) -> None:
        """超过 maxCount、少于 minCount 都拒。"""
        over = mr.edit_reference(
            self.package, CARD, "posts",
            {"type": "bounded_set", "refKind": "location", "itemType": "ref",
             "maxCount": 1,
             "default": [location_ref("boardA", "port"),
                         location_ref("boardB", "port")]}, self.index)
        self.assertFalse(over.ok)
        self.assertIn("maxCount", over.diagnostics[0].message)

        under = mr.edit_reference(
            self.package, CARD, "posts",
            {"type": "bounded_set", "refKind": "location", "itemType": "ref",
             "maxCount": 3, "minCount": 2,
             "default": [location_ref("boardA", "port")]}, self.index)
        self.assertFalse(under.ok)
        self.assertIn("minCount", under.diagnostics[0].message)

    def test_duplicate_member_rejected(self) -> None:
        """同一引用出现两次 → 拒绝，并定位到具体成员下标。"""
        result = mr.edit_reference(
            self.package, CARD, "posts",
            {"type": "bounded_set", "refKind": "location", "itemType": "ref",
             "maxCount": 3,
             "default": [location_ref("boardA", "port"),
                         location_ref("boardA", "port")]}, self.index)
        self.assertFalse(result.ok)
        self.assertIn("[1]", result.diagnostics[0].path, "要定位到重复的那个成员")

    def test_set_member_wrong_attribution_rejected(self) -> None:
        """集合里某一项错属 → 定位到那一项。"""
        result = mr.edit_reference(
            self.package, CARD, "posts",
            {"type": "bounded_set", "refKind": "location", "itemType": "ref",
             "maxCount": 3,
             "default": [location_ref("boardA", "port"),
                         location_ref("boardC", "port")]}, self.index)
        self.assertFalse(result.ok)
        self.assertIn("[1]", result.diagnostics[0].path)

    # ---- 保稿 ----

    def test_failure_preserves_inputs(self) -> None:
        """失败时输入包、候选索引都不变（`package=None`）。"""
        before_package = json.dumps(self.package, sort_keys=True,
                                    ensure_ascii=False)
        before_index = json.dumps(self.index, sort_keys=True, ensure_ascii=False)
        for declaration in (
                {"type": "ref", "refKind": "location",
                 "default": location_ref("boardC", "port")},
                {"type": "ref", "refKind": "real_state", "default": "x"},
                {"type": "bounded_set", "refKind": "location",
                 "itemType": "ref", "maxCount": 0,
                 "default": [location_ref("boardA", "port")]},
        ):
            result = mr.edit_reference(self.package, CARD, "probe", declaration,
                                       self.index)
            self.assertFalse(result.ok)
            self.assertIsNone(result.package, "失败不给新包，保住草稿")
        self.assertEqual(before_package,
                         json.dumps(self.package, sort_keys=True,
                                    ensure_ascii=False))
        self.assertEqual(before_index,
                         json.dumps(self.index, sort_keys=True, ensure_ascii=False))

    # ---- 索引 ----

    def test_reference_index_covers_all_kinds(self) -> None:
        """索引覆盖 13 种 refKind，且与单查一致；不同工程重新计算。"""
        self.assertEqual(set(self.index), set(mr.SCALAR_REF_KINDS))
        for kind in mr.SCALAR_REF_KINDS:
            self.assertEqual(self.index[kind],
                             mr.reference_candidates(self.project, kind),
                             f"{kind} 的口径要与单查一致")
        # 换一个「没有地图」的工程再算，location 必须跟着变
        empty = {"document": {"definitions": [], "flows": [],
                              "initialSetup": {"materials": [], "cards": []}}}
        other = mr.reference_index(empty)
        self.assertEqual(other["location"], [], "不同工程要重新计算索引")
        self.assertNotEqual(other["location"], self.index["location"])

    # ---- 真实保存重开 ----

    def test_save_and_reopen(self) -> None:
        """原生 save/read 真实落盘重开：home、双地点集合、未改字段都要对。"""
        written = mr.edit_reference(
            self.package, CARD, "posts",
            {"type": "bounded_set", "refKind": "location", "itemType": "ref",
             "maxCount": 3,
             "default": [location_ref("boardA", "port"),
                         location_ref("boardB", "port")]}, self.index)
        self.assertTrue(written.ok, [d.message for d in written.diagnostics])
        with_home = mr.edit_reference(
            written.package, CARD, "home",
            {"type": "ref", "refKind": "location",
             "default": location_ref("boardA", "port")}, self.index)
        self.assertTrue(with_home.ok, [d.message for d in with_home.diagnostics])

        with tempfile.TemporaryDirectory(prefix="m005-write_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(with_home.package, target)
            self.assertTrue(saved.ok, [d.message for d in saved.diagnostics])
            self.assertTrue(target.exists(), "文件要真的落盘")
            raw = target.read_text(encoding="utf-8")
            reopened = md.read_material_package(raw)
            self.assertTrue(reopened.ok,
                            [d.message for d in reopened.diagnostics])

        attrs = attributes(reopened.package)
        self.assertEqual(attrs["home"]["default"],
                         location_ref("boardA", "port"))
        self.assertTrue(attrs["home"]["nullable"], "nullable 要活过重开")
        self.assertEqual([one["mapId"] for one in attrs["posts"]["default"]],
                         ["boardA", "boardB"], "双地点都要活过重开")
        self.assertEqual(attrs["cost"], {"type": "integer", "default": 3},
                         "未改字段不能被动过")


class C494EffectiveMinCountTests(unittest.TestCase):
    """C494：集合下限要按**有效声明**验证。

    缺陷：`edit_reference` 的集合分支用 `declaration.get("minCount", 0)` 验值，
    合并那一步却继承了同字段**现有**的 `minCount`。于是「保留旧 minCount=2、
    只给一项」也成功，结果里同时留着 `minCount=2` 与单成员 `default`。

    有效下限的取法（C494 第 1 条）：显式给出的优先 → 缺省继承同字段现有值 → 都没有按 0。
    """

    def setUp(self) -> None:
        self.project = sample_project()
        self.package = material_package()
        self.index = mr.reference_index(self.project)
        # 先按 minCount=2 / maxCount=3 写入两项，作为「已有下限」的基线
        seeded = mr.edit_reference(
            self.package, CARD, "ports",
            {"type": "bounded_set", "refKind": "location", "itemType": "ref",
             "maxCount": 3, "minCount": 2,
             "default": [location_ref("boardA", "port"),
                         location_ref("boardB", "port")]}, self.index)
        self.assertTrue(seeded.ok, [d.message for d in seeded.diagnostics])
        self.package = seeded.package
        self.assertEqual(attributes(self.package)["ports"]["minCount"], 2)

    def test_one_member_rejected_when_existing_min_count_kept(self) -> None:
        """不显式给下限 → 继承现有 minCount=2 → 一项必须被拒且保稿。"""
        before = json.dumps(self.package, sort_keys=True, ensure_ascii=False)
        result = mr.edit_reference(
            self.package, CARD, "ports",
            {"type": "bounded_set", "refKind": "location", "itemType": "ref",
             "maxCount": 3,
             "default": [location_ref("boardA", "port")]}, self.index)
        self.assertFalse(result.ok, "一项不该在 minCount=2 下通过")
        self.assertIsNone(result.package, "失败时不该给出新包")
        self.assertTrue(result.diagnostics)
        self.assertIn(".ports.default", result.diagnostics[0].path)
        self.assertIn("minCount 2", result.diagnostics[0].message,
                      "要说明是下限不足")
        self.assertEqual(
            json.dumps(self.package, sort_keys=True, ensure_ascii=False), before,
            "输入包不能被改动")

    def test_two_members_accepted_when_existing_min_count_kept(self) -> None:
        """保留 minCount=2、给两项 → 通过，且下限仍是 2。"""
        result = mr.edit_reference(
            self.package, CARD, "ports",
            {"type": "bounded_set", "refKind": "location", "itemType": "ref",
             "maxCount": 3,
             "default": [location_ref("boardB", "port"),
                         location_ref("boardA", "port")]}, self.index)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        got = attributes(result.package)["ports"]
        self.assertEqual(len(got["default"]), 2)
        self.assertEqual(got["minCount"], 2, "继承来的下限要保留")
        self.assertEqual([one["mapId"] for one in got["default"]],
                         ["boardB", "boardA"], "顺序按作者给的保存")

    def test_explicit_lower_min_count_accepts_one_member(self) -> None:
        """**显式**把下限降到 1 → 一项通过，且写回的 minCount 就是 1。"""
        result = mr.edit_reference(
            self.package, CARD, "ports",
            {"type": "bounded_set", "refKind": "location", "itemType": "ref",
             "maxCount": 3, "minCount": 1,
             "default": [location_ref("boardA", "port")]}, self.index)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        got = attributes(result.package)["ports"]
        self.assertEqual(len(got["default"]), 1)
        self.assertEqual(got["minCount"], 1,
                         "显式下限优先，不能又留回旧值 2")

    def test_effective_min_count_cannot_exceed_max_count(self) -> None:
        """继承来的下限也要和本次 maxCount 比：2 > 1 必须拒。"""
        result = mr.edit_reference(
            self.package, CARD, "ports",
            {"type": "bounded_set", "refKind": "location", "itemType": "ref",
             "maxCount": 1,
             "default": [location_ref("boardA", "port")]}, self.index)
        self.assertFalse(result.ok)
        self.assertIsNone(result.package)
        self.assertIn(".ports.minCount", result.diagnostics[0].path)


if __name__ == "__main__":
    unittest.main()
